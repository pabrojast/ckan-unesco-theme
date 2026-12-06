# encoding: utf-8

'''plugin.py

'''
import ckan.plugins as plugins
import ckan.plugins.toolkit as toolkit
from ckan.lib.plugins import DefaultTranslation
import shapely.geometry
import json
import os
import ckanext.schemingdcat.utils as utils
from flask import Blueprint
from ckanext.theme_ejemplo.controller import MyLogica
# AI for Water Management (added by Jorgen Van Der Biest): see ai_water.py
from . import ai_water
from . import helpers
from . import actions as custom_actions
from . import auth as custom_auth
from . import model as membership_model
from . import approvals
from . import cache as anon_cache
from . import completeness
from . import db_fork_safety
from . import pageview_tracking
from . import ranking
from . import home_v2  # Home page v2 (added by Jorgen Van Der Biest)
from . import initiative  # Initiative pages (added by Jorgen Van Der Biest)
from . import initiative_membership, initiative_membership_views
from . import initiative_hub, initiative_hub_views  # Initiative hub: formato nuevo de página de iniciativa
from . import search as theme_search
from .utils import normalize_user_image_url
import logging
from functools import lru_cache
import time

# Configurar logging
log = logging.getLogger(__name__)

# Debe correr en el import (la carga de la app en el master de uWSGI) para
# que el hook postfork quede registrado antes de que se creen los workers.
db_fork_safety.init_postfork()

# Orden por defecto en /dataset: mejor metadata primero, empates por fecha.
# Usa el campo con cero-padding porque Solr lo indexa como string.
DEFAULT_DATASET_SORT = 'metadata_completeness_sort desc, metadata_modified desc'
# qf del core (ckan.lib.search.query.QUERY_FIELDS) + campos n-grama.
PARTIAL_MATCH_QF = ('name^4 title^4 tags^2 groups^2 text '
                    'title_ngram^0.8 name_ngram^0.5 abstract_ngram^0.2')

# TTL caches para evitar llamadas repetidas en helpers costosos
_courses_cache = {'data': None, 'expires': 0}
_member_states_cache = {'data': None, 'expires': 0}
_initiatives_cache = {'data': None, 'expires': 0}
_recently_added_datasets_cache = {'data': None, 'expires': 0}
_recently_added_documents_cache = {'data': None, 'expires': 0}

def _get_cache_ttl(config_key, default):
    try:
        return max(0, toolkit.asint(toolkit.config.get(config_key, default)))
    except Exception:
        return default

class ThemeEjemploPlugin(plugins.SingletonPlugin, DefaultTranslation):
        '''An example theme plugin.

        '''
        # Declare that this class implements IConfigurer.
        plugins.implements(plugins.IConfigurer)
        plugins.implements(plugins.IBlueprint)
        plugins.implements(plugins.ITemplateHelpers)
        plugins.implements(plugins.IPackageController, inherit=True)
        plugins.implements(plugins.ITranslation)
        plugins.implements(plugins.IActions)
        plugins.implements(plugins.IAuthFunctions)
        plugins.implements(plugins.IClick)
        plugins.implements(plugins.IMiddleware, inherit=True)
        plugins.implements(plugins.IFacets, inherit=True)

        def __init__(self, name=None):
            super().__init__(name=name)
            # Cache para mejorar rendimiento
            self._organization_cache = {}
        
        #this fix solr-bbox search
        #for ckan v2.9
        def before_index(self, dataset_dict):
            return self.before_dataset_index(dataset_dict)
        #for ckan v2.10
        def before_dataset_index(self, dataset_dict):
            """
            Optimizado para mejor rendimiento:
            - Reducción de llamadas a APIs
            - Mejor manejo de errores
            - Logging apropiado
            """
            try:
                package_id = dataset_dict.get('id')
                
                # Evitar llamadas costosas en indexación (habilitar solo si es imprescindible)
                featured_ = 'no'  # Valor por defecto
                if toolkit.asbool(toolkit.config.get('ckanext.theme_ejemplo.index_followers', False)):
                    try:
                        sysadmin_context = {
                            'user': 'ckan.system',
                            'ignore_auth': True
                        }
                        package = toolkit.get_action('dataset_follower_list')(sysadmin_context, {'id': package_id})

                        # to define featured dataset
                        if package and any(user.get('sysadmin', False) for user in package):
                            featured_ = 'yes'
                    except Exception as e:
                        log.warning(f"Error getting followers for dataset {package_id}: {e}")

                dataset_dict['followers'] = featured_

                #better compatibility    
                if 'dcat_type' not in dataset_dict or not dataset_dict['dcat_type']:
                    dataset_dict['dcat_type'] = 'http://inspire.ec.europa.eu/metadata-codelist/ResourceType/dataset'

                # Optimización spatial: Procesamiento más eficiente
                self._process_spatial_data(dataset_dict)
                
                # Procesamiento de facetas optimizado
                self._process_facets(dataset_dict)

                # Solo texto del abstract: todas las traducciones y notes legacy.
                abstract = theme_search.dataset_abstract_text(dataset_dict)
                if abstract:
                    dataset_dict['abstract_ngram'] = abstract
                else:
                    dataset_dict.pop('abstract_ngram', None)
                
                # Sanitizar campos para evitar problemas con atomic updates de Solr
                self._sanitize_solr_fields(dataset_dict)

                # Completitud de metadatos → campos indexados para facet/sort
                try:
                    score, category = completeness.for_index(dataset_dict)
                    if score is not None:
                        dataset_dict['metadata_completeness'] = score
                        dataset_dict['metadata_completeness_category'] = category
                        dataset_dict['metadata_completeness_sort'] = \
                            completeness.sort_value(score)
                except Exception as e:
                    log.warning(f"Completeness indexing skipped for {package_id}: {e}")

                # Vistas y descargas → Solr, para que el orden "Popular"
                # funcione. CKAN core llena views_total/views_recent desde su
                # TrackingSummary (lib/search/index.py), que aquí está vacía:
                # el conteo vive en tracking_dataset_stats.
                try:
                    name = dataset_dict.get('name')
                    if name:
                        tracking = helpers.get_dataset_tracking(name)
                        dataset_dict['views_total'] = tracking.get('total', 0)
                        dataset_dict['views_recent'] = tracking.get('recent', 0)
                except Exception as e:
                    log.warning(f"View indexing skipped for {package_id}: {e}")

                return dataset_dict
            
            except Exception as e:
                log.error(f"Error in before_dataset_index for dataset {dataset_dict.get('id', 'unknown')}: {e}")
                return dataset_dict

        # for ckan v2.9
        def before_search(self, search_params):
            return self.before_dataset_search(search_params)
        # for ckan v2.10
        def before_dataset_search(self, search_params):
            """Exclude documents from the Datasets tab on group/org pages.
            En /dataset, sin busqueda ni orden elegido, ordenar por
            completitud de metadatos (mejor metadata primero)."""
            try:
                from flask import request as flask_request
                endpoint = flask_request.endpoint or ''
                # Initiative hub: las búsquedas de su portada eligen los tipos
                # ellas mismas (también piden documentos) y se marcan con
                # ext_initiative_hub para que este filtro no las vacíe.
                from ckanext.theme_ejemplo.initiative_hub_rules import is_hub_search
                if endpoint in ('group.read', 'organization.read') and not is_hub_search(search_params):
                    fq = search_params.get('fq', '')
                    search_params['fq'] = fq + ' -type:documents -type:learning'
                # schemingdcat reemplaza /dataset con su blueprint
                # dataset_rate_limit (views.py), asi que el endpoint real
                # en produccion es dataset_rate_limit.search.
                if (endpoint in ('dataset.search', 'dataset_rate_limit.search')
                        and not search_params.get('sort')
                        and not (search_params.get('q') or '').strip('*: ')):
                    search_params['sort'] = DEFAULT_DATASET_SORT
            except RuntimeError:
                pass
            self._enable_partial_match(search_params)
            return search_params

        @staticmethod
        def _enable_partial_match(search_params):
            """Suma los campos n-grama al ``qf`` para que una palabra a medio
            escribir ("hidro", "quali") encuentre datasets por título, nombre
            y abstract. Los campos deben existir en schema.xml; abstract_ngram
            requiere reindexar. Boost bajo: se favorece el título completo.

            No se toca si quien llama trae su propio ``qf`` ni en consultas
            de campo (``campo:valor``), que el core no pasa por dismax.
            """
            if not toolkit.asbool(toolkit.config.get(
                    'ckanext.theme_ejemplo.search_partial_match', True)):
                return
            q = (search_params.get('q') or '').strip()
            if not q or ':' in q or search_params.get('qf'):
                return
            search_params['qf'] = PARTIAL_MATCH_QF

        def _process_spatial_data(self, dataset_dict):
            """Procesamiento optimizado de datos espaciales"""
            if 'spatial' in dataset_dict and dataset_dict['spatial']:
                return
                
            try:
                coords = {
                    'xmin': dataset_dict.get('xmin'),
                    'xmax': dataset_dict.get('xmax'),
                    'ymin': dataset_dict.get('ymin'),
                    'ymax': dataset_dict.get('ymax')
                }
                
                # Verificar que todas las coordenadas existen
                if not all(value is not None and value != '' for value in coords.values()):
                    return
                
                # Convertir a float una sola vez
                try:
                    coords = {k: float(v) for k, v in coords.items()}
                except ValueError as e:
                    log.warning(f"Error converting coordinates to float: {e}")
                    return
                
                # Validar rangos
                if not self._is_within_valid_range(coords['xmin'], coords['ymin']) or \
                   not self._is_within_valid_range(coords['xmax'], coords['ymax']):
                    log.warning(f"Coordinates out of valid range for dataset {dataset_dict.get('id')}")
                    return
                
                # Crear geometría WKT
                bbox = shapely.geometry.box(coords['xmin'], coords['ymin'], 
                                          coords['xmax'], coords['ymax'])
                
                if 'spatial_geom' not in dataset_dict or not dataset_dict['spatial_geom']:
                    dataset_dict['spatial_geom'] = bbox.wkt
                    
            except Exception as e:
                log.error(f"Error processing spatial data: {e}")

        @staticmethod
        def _is_within_valid_range(x, y):
            """Función estática para validación de coordenadas"""
            return -180 <= x <= 180 and -90 <= y <= 90

        def _process_facets(self, dataset_dict):
            """Procesamiento optimizado de facetas con mejor manejo de campos multiidioma"""
            try:
                facets_dict = utils.get_facets_dict()
                for facet, label in facets_dict.items():
                    data = dataset_dict.get(facet)
                    if data:
                        if isinstance(data, str):
                            try:
                                if facet == "spatial":
                                    dataset_dict[facet] = json.dumps(data)
                                else:
                                    # Verificar si es JSON válido antes de procesar
                                    parsed_data = json.loads(data)
                                    
                                    # Manejo especial para campos multiidioma
                                    if isinstance(parsed_data, dict):
                                        # Si es un diccionario con códigos de idioma como claves
                                        if self._contains_language_codes(parsed_data):
                                            # Serializar como JSON string para evitar problemas de atomic update
                                            dataset_dict[facet] = json.dumps(parsed_data)
                                        else:
                                            dataset_dict[facet] = parsed_data
                                    elif isinstance(parsed_data, list):
                                        # Manejar listas que pueden contener objetos con códigos de idioma
                                        dataset_dict[facet] = self._sanitize_list_for_solr(parsed_data)
                                    else:
                                        dataset_dict[facet] = parsed_data
                                        
                            except json.JSONDecodeError:
                                # Si no es JSON válido, mantener como string
                                dataset_dict[facet] = data
                            except Exception as e:
                                log.warning(f"Error processing facet {facet}: {e}")
                                dataset_dict[facet] = data
                    else:
                        dataset_dict.pop(facet, None)  # Más eficiente que 'del'
            except Exception as e:
                log.error(f"Error processing facets: {e}")
        
        def _contains_language_codes(self, data_dict):
            """Verificar si el diccionario contiene códigos de idioma como claves"""
            language_codes = ['en', 'es', 'fr', 'de', 'it', 'pt', 'ar', 'zh', 'ja', 'ru']
            if isinstance(data_dict, dict):
                return any(key in language_codes for key in data_dict.keys())
            return False
        
        def _sanitize_list_for_solr(self, data_list):
            """Sanitizar listas para evitar problemas con Solr atomic updates"""
            try:
                sanitized = []
                for item in data_list:
                    if isinstance(item, dict) and self._contains_language_codes(item):
                        # Convertir dictionaries con códigos de idioma a JSON string
                        sanitized.append(json.dumps(item))
                    else:
                        sanitized.append(item)
                return sanitized
            except Exception as e:
                log.warning(f"Error sanitizing list for Solr: {e}")
                return data_list
        
        def _sanitize_solr_fields(self, dataset_dict):
            """
            Sanitizar todos los campos del dataset para evitar problemas con Solr atomic updates.
            Especialmente importante para campos que pueden contener códigos de idioma como 'fr'
            """
            try:
                # Campos que frecuentemente causan problemas con atomic updates
                problematic_fields = [
                    'title', 'description', 'notes', 'title_translated', 'notes_translated',
                    'theme', 'theme_eu', 'language', 'alternate_identifier', 'theme_inspire',
                    'keywords', 'tags', 'extras', 'resources'
                ]
                
                for field in problematic_fields:
                    if field in dataset_dict:
                        value = dataset_dict[field]
                        dataset_dict[field] = self._sanitize_field_value(value, field)
                
                # Buscar y sanitizar cualquier campo que contenga diccionarios con códigos de idioma
                for key, value in list(dataset_dict.items()):
                    if isinstance(value, dict) and self._contains_language_codes(value):
                        dataset_dict[key] = json.dumps(value)
                        log.debug(f"Sanitized field {key} containing language codes")
                        
            except Exception as e:
                log.error(f"Error sanitizing Solr fields: {e}")
        
        def _sanitize_field_value(self, value, field_name):
            """Sanitizar un valor específico de campo"""
            try:
                if isinstance(value, str):
                    # Intentar parsear como JSON
                    try:
                        parsed = json.loads(value)
                        if isinstance(parsed, dict) and self._contains_language_codes(parsed):
                            return json.dumps(parsed)  # Re-serialize para asegurar formato correcto
                        return value
                    except json.JSONDecodeError:
                        return value
                        
                elif isinstance(value, dict):
                    if self._contains_language_codes(value):
                        return json.dumps(value)
                    return value
                    
                elif isinstance(value, list):
                    return self._sanitize_list_for_solr(value)
                    
                return value
                
            except Exception as e:
                log.warning(f"Error sanitizing field {field_name}: {e}")
                return value

        # ── Tracking injection hooks ──────────────────────────────────────

        def after_dataset_show(self, context, pkg_dict):
            """Inject tracking_summary from materialized views into pkg_dict."""
            try:
                name = pkg_dict.get('name')
                if name:
                    tracking = helpers.get_dataset_tracking(name)
                    pkg_dict['tracking_summary'] = {
                        'total': tracking.get('total', 0),
                        'recent': tracking.get('recent', 0),
                    }
                for res in pkg_dict.get('resources', []):
                    rid = res.get('id')
                    if rid:
                        dl = helpers.get_resource_downloads(rid)
                        res['tracking_summary'] = {
                            'total': dl.get('total', 0),
                            'recent': 0,
                        }
                completeness.inject(pkg_dict)
            except Exception as e:
                log.debug(f"Tracking injection skipped: {e}")

        def after_dataset_search(self, search_results, search_params):
            """Inject tracking_summary into search results for view-count badges."""
            try:
                for pkg_dict in search_results.get('results', []):
                    name = pkg_dict.get('name')
                    if name:
                        tracking = helpers.get_dataset_tracking(name)
                        pkg_dict['tracking_summary'] = {
                            'total': tracking.get('total', 0),
                            'recent': tracking.get('recent', 0),
                        }
                    completeness.inject(pkg_dict)
            except Exception as e:
                log.debug(f"Tracking injection in search skipped: {e}")
            return search_results

        # IFacets — defensivo: schemingdcat reemplaza el dict de facets y
        # resuelve labels con facets_dict.get(); sin esta entrada el facet
        # de completitud saldría sin etiqueta.
        def dataset_facets(self, facets_dict, package_type):
            facets_dict.setdefault('metadata_completeness_category',
                                   toolkit._('Metadata completeness'))
            return facets_dict

        # IMiddleware
        def make_middleware(self, app, config):
            """Registra los hooks de caché anónimo cuando recibimos la app Flask.

            CKAN invoca ``make_middleware`` tanto para el stack Flask como
            para el legacy Pylons (en versiones de transición). El registro
            es idempotente: sólo se aplica si la app expone before/after
            request (Flask) y se ignora silenciosamente en otros casos.
            """
            # El conteo de vistas debe registrarse ANTES que la caché anónima:
            # Flask ejecuta los before_request en orden de registro y la caché
            # puede cortar con un HIT, así contamos también esos hits.
            try:
                pageview_tracking.init_app(app)
            except Exception as e:
                log.warning(f"No se pudo registrar el conteo de vistas: {e}")
            try:
                anon_cache.init_app(app)
            except Exception as e:
                log.warning(f"No se pudo registrar el caché anónimo: {e}")
            try:
                db_fork_safety.init_app(app)
            except Exception as e:
                log.warning(f"No se pudo registrar el saneador de sesión: {e}")
            return app

        def update_config(self, config):
            # Activity precede al tema en dev. Dar prioridad sólo a las
            # correcciones puntuales, respetando los overrides del operador.
            overrides_path = os.path.join(os.path.dirname(__file__), 'templates', 'overrides')
            extra_paths = [path.strip() for path in
                           (config.get('extra_template_paths') or '').split(',') if path.strip()]
            if overrides_path not in extra_paths:
                config['extra_template_paths'] = ','.join(extra_paths + [overrides_path])
            # Add this plugin's templates dir to CKAN's extra_template_paths, so
            # that CKAN will use this plugin's custom templates.
            # 'templates' is the path to the templates dir, relative to this
            # plugin.py file.
            toolkit.add_template_directory(config, 'templates')
            #para el css y archivos necesarios
            toolkit.add_public_directory(config,'public')
            #Assets
            toolkit.add_resource('public', 'theme')

            # Create membership_request table if needed
            membership_model.init_db()
            initiative_membership.init_db()
            initiative_hub.init_db()  # Initiative hub
            # Create featured_publication table if needed
            membership_model.init_featured_publications_db()
            # Create bug_ticket table if needed
            membership_model.init_bug_tickets_db()
            # Create portal_card table if needed
            membership_model.init_portal_cards_db()
            # Create ihpix_content table if needed
            membership_model.init_ihpix_content_db()
            # Create ihpix_activity table if needed
            membership_model.init_ihpix_activities_db()
            # Create ihpix_activity_link table (adjuntos) if needed
            membership_model.init_ihpix_activity_links_db()
            # Working groups (workspaces por Output) + ledger de contribuciones
            membership_model.init_ihpix_working_groups_db()
            # Create ihpix_country_summary table if needed
            membership_model.init_ihpix_country_summary_db()
            from ckanext.theme_ejemplo import ihpix_store
            ihpix_store.init_db()
            from ckanext.theme_ejemplo import ihpix_group_store
            ihpix_group_store.init_db()
            # Create initiative_request table if needed
            membership_model.init_initiative_requests_db()
            # Create open_learning_course table if needed
            membership_model.init_open_learning_courses_db()
            # Create lightweight page-view tracking tables if needed
            membership_model.init_pageview_tracking_db()
            # Create contribution_score table if needed
            membership_model.init_contribution_scores_db()

        def get_blueprint(self):
            
            blueprint = Blueprint(self.name, self.__module__)        
        
            blueprint.add_url_rule(
                u'/memberstates',
                u'memberstates',
                MyLogica.memberstates,
                methods=['GET']
            )
            
            blueprint.add_url_rule(
                u'/thematicbuilder',
                u'thematicbuilder',
                MyLogica.thematicbuilder,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/ihpix',
                u'ihpix',
                MyLogica.ihpix,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/ihpix/outputs',
                u'ihpix_outputs',
                MyLogica.ihpix_outputs,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/ihpix/report',
                u'ihpix_report',
                MyLogica.ihpix_report,
                methods=['GET', 'POST']
            )

            blueprint.add_url_rule(
                u'/ihpix/report/<id>/edit',
                u'ihpix_report_edit',
                MyLogica.ihpix_report_edit,
                methods=['GET', 'POST']
            )

            blueprint.add_url_rule(
                u'/ihpix/report/<id>/delete',
                u'ihpix_report_delete_view',
                MyLogica.ihpix_report_delete_view,
                methods=['POST']
            )

            blueprint.add_url_rule(
                u'/ihpix/my-reports',
                u'ihpix_my_reports',
                MyLogica.ihpix_my_reports,
                methods=['GET']
            )

            # Preview de Markdown para el kit de formularios (CKAN 2.10 no
            # expone /api/util/markdown)
            blueprint.add_url_rule(
                u'/ihpix/markdown-preview',
                u'ihpix_markdown_preview',
                MyLogica.ihpix_markdown_preview,
                methods=['POST']
            )
            # Puentes al ecosistema: publicación inline y propuesta de cursos
            blueprint.add_url_rule(
                u'/ihpix/publications',
                u'ihpix_publication_create',
                MyLogica.ihpix_publication_create_view,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ihpix/courses/propose',
                u'ihpix_course_propose',
                MyLogica.ihpix_course_propose_view,
                methods=['POST']
            )

            # Páginas navegables (fase iii): por Output, por PA, contribuidores
            blueprint.add_url_rule(
                u'/ihpix/outputs/<code>',
                u'ihpix_output_detail',
                MyLogica.ihpix_output_detail,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ihpix/priority-area/<pa>',
                u'ihpix_priority_area',
                MyLogica.ihpix_priority_area,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ihpix/contributors',
                u'ihpix_contributors',
                MyLogica.ihpix_contributors,
                methods=['GET']
            )

            # Working groups (fase iv)
            blueprint.add_url_rule(
                u'/ihpix/workspaces',
                u'ihpix_workspaces',
                MyLogica.ihpix_workspaces,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ihpix/workspaces/<code>',
                u'ihpix_workspace_detail',
                MyLogica.ihpix_workspace_detail,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ihpix/workspaces/<code>/join',
                u'ihpix_workspace_join',
                MyLogica.ihpix_workspace_join,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ihpix/workspaces/<code>/leave',
                u'ihpix_workspace_leave',
                MyLogica.ihpix_workspace_leave,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ihpix/workspaces/<code>/members',
                u'ihpix_workspace_members',
                MyLogica.ihpix_workspace_members,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ihpix/workspaces/<code>/members/process',
                u'ihpix_workspace_member_process_view',
                MyLogica.ihpix_workspace_member_process_view,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/workspaces',
                u'ihpix_workspaces_admin',
                MyLogica.ihpix_workspaces_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/workspaces/update',
                u'ihpix_workspaces_admin_update',
                MyLogica.ihpix_workspaces_admin_update,
                methods=['POST']
            )

            blueprint.add_url_rule(
                u'/ihpix/dashboard',
                u'ihpix_dashboard',
                MyLogica.ihpix_dashboard,
                methods=['GET']
            )

            # Dashboards de progreso IHP-IX (una vista, cinco ámbitos)
            blueprint.add_url_rule(
                u'/ihpix/progress',
                u'ihpix_progress',
                MyLogica.ihpix_progress,
                methods=['GET'],
                defaults={'scope': 'overall', 'value': None}
            )
            blueprint.add_url_rule(
                u'/ihpix/progress/pa/<value>',
                u'ihpix_progress_pa',
                MyLogica.ihpix_progress,
                methods=['GET'],
                defaults={'scope': 'pa'}
            )
            blueprint.add_url_rule(
                u'/ihpix/progress/output/<value>',
                u'ihpix_progress_output',
                MyLogica.ihpix_progress,
                methods=['GET'],
                defaults={'scope': 'output'}
            )
            blueprint.add_url_rule(
                u'/ihpix/progress/flagship/<value>',
                u'ihpix_progress_flagship',
                MyLogica.ihpix_progress,
                methods=['GET'],
                defaults={'scope': 'flagship'}
            )
            blueprint.add_url_rule(
                u'/ihpix/progress/ctwg/<value>',
                u'ihpix_progress_ctwg',
                MyLogica.ihpix_progress,
                methods=['GET'],
                defaults={'scope': 'ctwg'}
            )

            blueprint.add_url_rule(
                u'/iot-portal',
                u'iot_portal',
                MyLogica.iot_portal,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/flood-drought-portal',
                u'flood_drought_portal',
                MyLogica.flood_drought_portal,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/citizen-science-portal',
                u'citizen_science_portal',
                MyLogica.citizen_science_portal,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/initiatives',
                u'initiatives',
                MyLogica.initiatives,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/memberstates/<name>',
                u'redirect_paises',
                MyLogica.redirect_to_group,
                methods=['GET']
    )
            # IMPORTANTE: /initiatives/request DEBE registrarse ANTES que la ruta
            # dinámica /initiatives/<name>. En este deployment las reglas comparten
            # match_compare_key, así que la precedencia la decide el ORDEN DE REGISTRO
            # (no la regla estático-sobre-dinámico de Werkzeug). Si se invierte, vuelve
            # el bucle ERR_TOO_MANY_REDIRECTS en /initiatives/request.
            blueprint.add_url_rule(
                u'/initiatives/request',
                u'request_initiative',
                MyLogica.request_initiative,
                methods=['GET', 'POST']
            )
            blueprint.add_url_rule(
                u'/initiatives/<name>',
                u'initiative_by_name',
                MyLogica.initiative_by_name,
                methods=['GET']
    )
# Deshabilita el registro de usuarios
#            blueprint.add_url_rule(
#                u'/user/register',
#                u'redirect_to_colab',
#                MyLogica.redirect_to_colab,
#                methods=['GET']
#    )

            # People directory
            blueprint.add_url_rule(
                u'/people',
                u'people_index',
                MyLogica.people_index,
                methods=['GET']
            )

            # Organization tabs
            blueprint.add_url_rule(
                u'/organization/<name>/people',
                u'organization_people',
                MyLogica.organization_people,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/organization/<name>/publications',
                u'organization_publications',
                MyLogica.organization_publications,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/organization/<name>/news',
                u'organization_news',
                MyLogica.organization_news,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/organization/<name>/events',
                u'organization_events',
                MyLogica.organization_events,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/organization/<name>/data-stories',
                u'organization_data_stories',
                MyLogica.organization_data_stories,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/organization/<name>/ihpix',
                u'organization_ihpix',
                MyLogica.organization_ihpix,
                methods=['GET']
            )

            # Group/Initiative tabs (News, Events, Publications, Members, Data Stories)
            blueprint.add_url_rule(
                u'/group/<name>/members',
                u'group_members',
                MyLogica.group_members,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/group/<name>/news',
                u'group_news',
                MyLogica.group_news,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/group/<name>/events',
                u'group_events',
                MyLogica.group_events,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/group/<name>/publications',
                u'group_publications',
                MyLogica.group_publications,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/group/<name>/data-stories',
                u'group_data_stories',
                MyLogica.group_data_stories,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/group/<name>/ihpix',
                u'group_ihpix',
                MyLogica.group_ihpix,
                methods=['GET']
            )

            # Membership request
            blueprint.add_url_rule(
                u'/organization/<name>/request-membership',
                u'request_membership',
                MyLogica.request_membership,
                methods=['GET', 'POST']
            )

            # Membership requests management dashboard
            blueprint.add_url_rule(
                u'/organization/<name>/membership-requests',
                u'membership_requests',
                MyLogica.membership_requests,
                methods=['GET', 'POST']
            )

            # Membership requests overview (multi-org landing page)
            blueprint.add_url_rule(
                u'/membership-requests',
                u'membership_requests_overview',
                MyLogica.membership_requests_overview,
                methods=['GET']
            )

            # Redirección legacy: /group/request -> /initiatives/request
            # (/group/request gana a group.read porque la clave de core ordena al
            # final; este redirect es seguro mientras /initiatives/request sirva el
            # formulario)
            blueprint.add_url_rule(
                u'/group/request',
                u'group_request_redirect',
                MyLogica.group_request_redirect,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/initiative-requests',
                u'initiative_requests_admin',
                MyLogica.initiative_requests_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/initiative-requests/<request_id>/process',
                u'initiative_request_process_view',
                MyLogica.initiative_request_process_view,
                methods=['POST']
            )

            # User profile tabs
            blueprint.add_url_rule(
                u'/user/<id>/documents',
                u'user_documents',
                MyLogica.user_documents,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/user/<id>/organizations',
                u'user_organizations',
                MyLogica.user_organizations,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/user/<id>/data-stories',
                u'user_data_stories',
                MyLogica.user_data_stories,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/user/<id>/news',
                u'user_news',
                MyLogica.user_news,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/user/<id>/events',
                u'user_events',
                MyLogica.user_events,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/user/<id>/ihpix',
                u'user_ihpix',
                MyLogica.user_ihpix,
                methods=['GET']
            )

            blueprint.add_url_rule(
                u'/dataset/<id>/resources_ajax',
                u'dataset_resources_ajax',
                MyLogica.dataset_resources_ajax,
                methods=['GET']
            )

            # Listados de organizaciones y grupos ordenados por contribución.
            # Sombrean organization.index / group.index del core: las reglas de
            # un blueprint de extensión se ordenan por encima de las del core
            # (flask_app.register_extension_blueprint), el mismo mecanismo que
            # usa schemingdcat para /dataset.
            # Sugerencias mientras se escribe (public/search-suggest.js)
            blueprint.add_url_rule(
                u'/api/theme/suggest',
                u'search_suggest',
                MyLogica.search_suggest,
                methods=['GET'],
            )
            blueprint.add_url_rule(
                u'/organization',
                u'organization_index',
                MyLogica.organization_index,
                methods=['GET'],
                strict_slashes=False,
            )
            blueprint.add_url_rule(
                u'/group',
                u'group_index',
                MyLogica.group_index,
                methods=['GET'],
                strict_slashes=False,
            )

            # Panel de estadísticas de uso (sysadmin)
            blueprint.add_url_rule(
                u'/ckan-admin/stats',
                u'stats_admin',
                MyLogica.stats_admin,
                methods=['GET']
            )

            # Featured datasets admin panel (sysadmin only)
            blueprint.add_url_rule(
                u'/ckan-admin/featured-datasets',
                u'featured_datasets_admin',
                MyLogica.featured_datasets_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-datasets/search',
                u'featured_datasets_search',
                MyLogica.featured_datasets_search,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-datasets/add',
                u'featured_datasets_add',
                MyLogica.featured_datasets_add,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-datasets/remove',
                u'featured_datasets_remove',
                MyLogica.featured_datasets_remove,
                methods=['POST']
            )

            # Featured publications admin panel (sysadmin only)
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications',
                u'featured_publications_admin',
                MyLogica.featured_publications_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/create',
                u'featured_publications_create',
                MyLogica.featured_publications_create,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/update',
                u'featured_publications_update',
                MyLogica.featured_publications_update,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/delete',
                u'featured_publications_delete',
                MyLogica.featured_publications_delete,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/reorder',
                u'featured_publications_reorder',
                MyLogica.featured_publications_reorder,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/upload-image',
                u'featured_publications_upload_image',
                MyLogica.featured_publications_upload_image,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-publications/import-legacy',
                u'featured_publications_import_legacy',
                MyLogica.featured_publications_import_legacy,
                methods=['POST']
            )

            # Featured viewers admin panel (sysadmin only).
            # Los datos viven en ckanext-pages; el gate de disponibilidad va en
            # la vista, no aquí: registrando las rutas siempre garantizamos que
            # `h.url_for('theme_ejemplo.featured_viewers_admin')` en header.html
            # nunca pueda lanzar BuildError.
            blueprint.add_url_rule(
                u'/ckan-admin/featured-viewers',
                u'featured_viewers_admin',
                MyLogica.featured_viewers_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-viewers/search',
                u'featured_viewers_search',
                MyLogica.featured_viewers_search,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-viewers/add',
                u'featured_viewers_add',
                MyLogica.featured_viewers_add,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-viewers/remove',
                u'featured_viewers_remove',
                MyLogica.featured_viewers_remove,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/featured-viewers/reorder',
                u'featured_viewers_reorder',
                MyLogica.featured_viewers_reorder,
                methods=['POST']
            )

            # Portal cards admin panel (sysadmin only)
            # Static routes must be registered before the wildcard <portal_id>
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/create',
                u'portal_cards_create',
                MyLogica.portal_cards_create,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/update',
                u'portal_cards_update',
                MyLogica.portal_cards_update,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/delete',
                u'portal_cards_delete',
                MyLogica.portal_cards_delete,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/reorder',
                u'portal_cards_reorder',
                MyLogica.portal_cards_reorder,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/upload-image',
                u'portal_cards_upload_image',
                MyLogica.portal_cards_upload_image,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/portal-cards/<portal_id>',
                u'portal_cards_admin',
                MyLogica.portal_cards_admin,
                methods=['GET']
            )

            # Open Learning courses: panel admin de curación + página pública
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning',
                u'open_learning_admin',
                MyLogica.open_learning_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning/set-status',
                u'open_learning_set_status',
                MyLogica.open_learning_set_status,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning/set-type',
                u'open_learning_set_type',
                MyLogica.open_learning_set_type,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning/sync',
                u'open_learning_sync_now',
                MyLogica.open_learning_sync_now,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning/search',
                u'open_learning_search',
                MyLogica.open_learning_search,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/open-learning/add',
                u'open_learning_add_course',
                MyLogica.open_learning_add_course,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/courses',
                u'courses',
                MyLogica.courses,
                methods=['GET']
            )

            # IHP-IX admin panel (sysadmin only)
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix',
                u'ihpix_content_admin',
                MyLogica.ihpix_content_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/content/update',
                u'ihpix_content_update',
                MyLogica.ihpix_content_update,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/content/upload-image',
                u'ihpix_content_upload_image',
                MyLogica.ihpix_content_upload_image,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities',
                u'ihpix_activities_admin',
                MyLogica.ihpix_activities_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/create',
                u'ihpix_activities_create',
                MyLogica.ihpix_activities_create,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/update',
                u'ihpix_activities_update',
                MyLogica.ihpix_activities_update,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/delete',
                u'ihpix_activities_delete',
                MyLogica.ihpix_activities_delete,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/bulk-delete',
                u'ihpix_activities_bulk_delete',
                MyLogica.ihpix_activities_bulk_delete,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/show',
                u'ihpix_activities_show',
                MyLogica.ihpix_activities_show,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/activities/upload-image',
                u'ihpix_activities_upload_image',
                MyLogica.ihpix_activities_upload_image,
                methods=['POST']
            )

            # IHP-IX reports review (sysadmin)
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/reports',
                u'ihpix_reports_admin',
                MyLogica.ihpix_reports_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/reports/review',
                u'ihpix_report_review_admin',
                MyLogica.ihpix_report_review_admin,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/reports/delete',
                u'ihpix_report_delete_admin',
                MyLogica.ihpix_report_delete_admin,
                methods=['POST']
            )

            # IHP-IX admin overview dashboard (sysadmin) — PDF 2026 spec
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/recompute-summary',
                u'ihpix_recompute_summary_view',
                MyLogica.ihpix_recompute_summary_view,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/overview',
                u'ihpix_admin_overview',
                MyLogica.ihpix_admin_overview,
                methods=['GET']
            )

            # IHP-IX: vincular instituciones heredadas con organizaciones (sysadmin)
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/institutions',
                u'ihpix_institutions_admin',
                MyLogica.ihpix_institutions_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/ihpix/institutions/link',
                u'ihpix_institutions_link',
                MyLogica.ihpix_institutions_link,
                methods=['POST']
            )

            # Bug ticket system
            blueprint.add_url_rule(
                u'/bug-tickets',
                u'bug_tickets_list',
                MyLogica.bug_tickets_list,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/bug-tickets/new',
                u'bug_tickets_new',
                MyLogica.bug_tickets_new,
                methods=['GET', 'POST']
            )
            blueprint.add_url_rule(
                u'/bug-tickets/<id>',
                u'bug_tickets_show',
                MyLogica.bug_tickets_show,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/bug-tickets/<id>/close',
                u'bug_tickets_close',
                MyLogica.bug_tickets_close,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/bug-tickets/<id>/update-status',
                u'bug_tickets_update_status',
                MyLogica.bug_tickets_update_status,
                methods=['POST']
            )

            # Sysadmin user management panel
            blueprint.add_url_rule(
                u'/ckan-admin/users',
                u'users_admin',
                MyLogica.users_admin,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/search',
                u'users_admin_search',
                MyLogica.users_admin_search,
                methods=['GET']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/create',
                u'users_admin_create',
                MyLogica.users_admin_create,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/reset-password',
                u'users_admin_reset_password',
                MyLogica.users_admin_reset_password,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/request-password-reset',
                u'users_admin_request_password_reset',
                MyLogica.users_admin_request_password_reset,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/delete',
                u'users_admin_delete',
                MyLogica.users_admin_delete,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/purge',
                u'users_admin_purge',
                MyLogica.users_admin_purge,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/reactivate',
                u'users_admin_reactivate',
                MyLogica.users_admin_reactivate,
                methods=['POST']
            )
            blueprint.add_url_rule(
                u'/ckan-admin/users/toggle-sysadmin',
                u'users_admin_toggle_sysadmin',
                MyLogica.users_admin_toggle_sysadmin,
                methods=['POST']
            )

            # Register /dataset/new explicitly BEFORE /dataset/<id> so that
            # Flask does not capture "new" as a dataset id.  We delegate to
            # the scheming CreateView which is what IDatasetForm would use.
            from ckanext.scheming.views import SchemingCreateView
            blueprint.add_url_rule(
                u'/dataset/new',
                u'dataset_new',
                SchemingCreateView.as_view(str(u'theme_dataset_new')),
                methods=['GET', 'POST'],
                defaults={u'package_type': u'dataset'},
            )

            # CKAN gives every extension rule the same sort key, so rules
            # are tried in plugin order and /dataset/<id> below answers
            # single-segment paths that belong to plugins loaded after this
            # one: the version comparison of ``activity`` and the per-dataset
            # exports of ``dcat``. Register them first and hand them over.
            def dataset_changes_multiple():
                if not plugins.plugin_loaded('activity'):
                    return toolkit.abort(404, toolkit._('Dataset not found'))
                from ckanext.activity.views import package_changes_multiple
                return package_changes_multiple()

            def dataset_dcat_export(_id, _format):
                if not plugins.plugin_loaded('dcat'):
                    return toolkit.abort(404, toolkit._('Dataset not found'))
                from ckanext.dcat.utils import read_dataset_page
                return read_dataset_page(_id, _format)

            blueprint.add_url_rule(
                u'/dataset/changes_multiple',
                u'dataset_changes_multiple',
                dataset_changes_multiple,
                methods=['GET']
            )
            # A dataset name cannot contain a dot, so a known suffix is
            # always a format.
            blueprint.add_url_rule(
                u'/dataset/<_id>.<any(xml, rdf, n3, ttl, jsonld):_format>',
                u'dataset_dcat_export',
                dataset_dcat_export,
                methods=['GET']
            )

            # Override CKAN core dataset read view with optimized version
            # that uses batch SQL for resource views instead of N+1 queries
            blueprint.add_url_rule(
                u'/dataset/<id>',
                u'dataset_read',
                lambda id: MyLogica.dataset_read('dataset', id),
                methods=['GET']
            )

            from ckanext.theme_ejemplo import ihpix_views
            ihpix_views.register(blueprint)
            from ckanext.theme_ejemplo import ihpix_group_views
            ihpix_group_views.register(blueprint)
            initiative.add_url_rules(blueprint)  # Initiative pages (added by Jorgen Van Der Biest)
            initiative_membership_views.register(blueprint)
            initiative_hub_views.register(blueprint)  # Initiative hub
            return blueprint
        
        def get_helpers(self):
            from ckanext.theme_ejemplo import ihpix_views
            from ckanext.theme_ejemplo.ihpix_navigation import navigation
            helpers_map = {
                 'ihpix_navigation': navigation,
                 'ihpix_pending_resource': ihpix_views.pending_resource,
                 'get_latest_courses': self.get_latest_courses,
                 'get_featured_datasets': self.get_featured_datasets,
                 'get_organization_image_by_name': self.get_organization_image_by_name,
                 'get_featured_datasets_filtered': self.get_featured_datasets_filtered,
                 'theme_ejemplo_get_featured_viewers': helpers.get_featured_viewers,
                 'theme_ejemplo_featured_viewers_available': helpers.featured_viewers_available,
                 'theme_ejemplo_get_paged_resources': helpers.get_paged_resources,
                 'theme_ejemplo_resource_presentation': helpers.resource_presentation,
                 'theme_ejemplo_is_sld': helpers.is_sld_resource,
                 'theme_ejemplo_markdown_excerpt': helpers.markdown_excerpt,
                 'theme_ejemplo_listing_noindex': helpers.listing_noindex,
                 'theme_ejemplo_site_statistics': self.get_site_statistics_cached,
                 'get_member_states_groups_list': self.get_member_states_groups_list,
                 'get_initiatives_groups_list': self.get_initiatives_groups_list,
                 # AI for Water Management (added by Jorgen Van Der Biest): see ai_water.py
                 **ai_water.get_helpers(),
                 'get_people_directory': helpers.get_people_directory,
                 'get_user_profile': helpers.get_user_profile,
                 'get_org_members_with_profiles': helpers.get_org_members_with_profiles,
                 'get_org_statistics': helpers.get_org_statistics,
                 'get_org_publications': helpers.get_org_publications,
                 'get_country_list': helpers.get_country_list,
                 'get_member_state_title': helpers.get_member_state_title,
                 'get_user_organizations': helpers.get_user_organizations,
                 'is_org_member': helpers.is_org_member,
                 'is_org_admin': helpers.is_org_admin,
                 # Textos configurables: gettext sin interpolación, con autoescape de Jinja.
                 'theme_ejemplo_translate_text': toolkit._,
                 'theme_ejemplo_normalize_user_image_url': normalize_user_image_url,
                 'get_pending_membership_requests_count': helpers.get_pending_membership_requests_count,
                 'get_user_admin_orgs': helpers.get_user_admin_orgs,
                 'has_pending_membership_request': helpers.has_pending_membership_request,
                 'get_recently_added': self.get_recently_added,
                 'get_featured_publications': helpers.get_featured_publications,
                 'get_open_bug_tickets_count': helpers.get_open_bug_tickets_count,
                 'get_pending_initiative_requests_count': helpers.get_pending_initiative_requests_count,
                 'get_pending_ihpix_reports_count': helpers.get_pending_ihpix_reports_count,
                 'get_ihpix_reporter': helpers.get_ihpix_reporter,
                 'ihpix_link_url': helpers.ihpix_link_url,
                 'ihpix_link_type_label': helpers.ihpix_link_type_label,
                 'get_ihpix_taxonomies': helpers.get_ihpix_taxonomies,
                 'ihpix_output_title': helpers.ihpix_output_title,
                 'ihpix_output_label': helpers.ihpix_output_label,
                 'ihpix_priority_area_for_output': helpers.ihpix_priority_area_for_output,
                 'ihpix_t': helpers.ihpix_t,
                 'ihpix_basemap': helpers.ihpix_basemap,
                 'ihpix_flagship_label': helpers.ihpix_flagship_label,
                 'ihpix_pages_url': helpers.ihpix_pages_url,
                 'ihpix_markdown': helpers.ihpix_markdown,
                 'ihpix_link_type_icon': helpers.ihpix_link_type_icon,
                 'ihpix_list_display': helpers.ihpix_list_display,
                 'ihpix_link_types': helpers.ihpix_link_types,
                 'ihpix_contribution_icon': helpers.ihpix_contribution_icon,
                 'get_pending_open_learning_count': helpers.get_pending_open_learning_count,
                 'get_pending_ihpix_wg_members_count': helpers.get_pending_ihpix_wg_members_count,
                 'get_user_ihpix_summary': helpers.get_user_ihpix_summary,
                 'ihpix_wg_role_label': helpers.ihpix_wg_role_label,
                 'ihpix_member_status_label': helpers.ihpix_member_status_label,
                 'ihpix_contribution_label': helpers.ihpix_contribution_label,
                 'get_my_pending_initiative_request': helpers.get_my_pending_initiative_request,
                 'theme_ejemplo_tracking_enabled': helpers.tracking_enabled,
                 'get_dataset_tracking': helpers.get_dataset_tracking,
                 'get_resource_downloads': helpers.get_resource_downloads,
                 'get_tracking_totals': helpers.get_tracking_totals,
                 'get_popular_datasets': helpers.get_popular_datasets,
                 'get_popular_resources': helpers.get_popular_resources,
                 'theme_ejemplo_completeness': completeness.get_completeness,
                 'get_contribution_rank': ranking.get_rank_for_group,
                 'get_review_queues': approvals.get_review_queues,
                 'get_review_queues_total': approvals.get_review_queues_total,
                 }
            # The learning catalogue is optional. Its helper is only defined by
            # ckanext-learning, and `{% if h.learning_enabled is defined %}`
            # does not protect a template: the helper registry raises
            # HelperError on an unknown name before `is defined` is evaluated,
            # so a site without the extension lost every HTML page (even the
            # error page) on 2026-10-05. Default to "disabled" instead.
            if not plugins.plugin_loaded('learning'):
                helpers_map['learning_enabled'] = lambda: False
            helpers_map.update(home_v2.get_helpers())  # Home page v2 (added by Jorgen Van Der Biest)
            helpers_map.update(initiative.get_helpers())  # Initiative pages (added by Jorgen Van Der Biest)
            helpers_map.update(initiative_membership_views.HELPERS)
            helpers_map.update(initiative_hub.get_helpers())  # Initiative hub
            return helpers_map

        # IActions
        def get_actions(self):
            from ckanext.theme_ejemplo import ihpix_collaboration, ihpix_reporting, ihpix_resources, ihpix_groups
            return {
                **ihpix_groups.ACTIONS,
                **initiative_membership.ACTIONS,
                **initiative_hub.ACTIONS,  # Initiative hub
                **ihpix_collaboration.ACTIONS,
                **ihpix_reporting.ACTIONS,
                'user_show': custom_actions.user_show,
                'user_update': custom_actions.user_update,
                'people_list': custom_actions.people_list,
                'organization_people': custom_actions.organization_people,
                'membership_request_create': custom_actions.membership_request_create,
                'membership_request_list': custom_actions.membership_request_list,
                'membership_request_process': custom_actions.membership_request_process,
                'membership_request_count': custom_actions.membership_request_count,
                'featured_dataset_list': custom_actions.featured_dataset_list,
                'featured_dataset_add': custom_actions.featured_dataset_add,
                'featured_dataset_remove': custom_actions.featured_dataset_remove,
                'featured_publication_list': custom_actions.featured_publication_list,
                'featured_publication_create': custom_actions.featured_publication_create,
                'featured_publication_update': custom_actions.featured_publication_update,
                'featured_publication_delete': custom_actions.featured_publication_delete,
                'featured_publication_reorder': custom_actions.featured_publication_reorder,
                'featured_publication_import_legacy': custom_actions.featured_publication_import_legacy,
                'portal_card_list': custom_actions.portal_card_list,
                'portal_card_create': custom_actions.portal_card_create,
                'portal_card_update': custom_actions.portal_card_update,
                'portal_card_delete': custom_actions.portal_card_delete,
                'portal_card_reorder': custom_actions.portal_card_reorder,
                'bug_ticket_create': custom_actions.bug_ticket_create,
                'bug_ticket_list': custom_actions.bug_ticket_list,
                'bug_ticket_show': custom_actions.bug_ticket_show,
                'bug_ticket_update': custom_actions.bug_ticket_update,
                'bug_ticket_api_list': custom_actions.bug_ticket_api_list,
                'admin_user_list': custom_actions.admin_user_list,
                'admin_user_reset_password': custom_actions.admin_user_reset_password,
                'admin_user_request_password_reset': custom_actions.admin_user_request_password_reset,
                'admin_user_delete': custom_actions.admin_user_delete,
                'admin_user_purge': custom_actions.admin_user_purge,
                'admin_user_reactivate': custom_actions.admin_user_reactivate,
                'admin_user_toggle_sysadmin': custom_actions.admin_user_toggle_sysadmin,
                'admin_user_create': custom_actions.admin_user_create,
                # IHP-IX content & activities
                'ihpix_content_list': custom_actions.ihpix_content_list,
                'ihpix_content_update': custom_actions.ihpix_content_update,
                'ihpix_activity_list': custom_actions.ihpix_activity_list,
                'ihpix_activity_show': custom_actions.ihpix_activity_show,
                'ihpix_activity_create': custom_actions.ihpix_activity_create,
                'ihpix_activity_update': custom_actions.ihpix_activity_update,
                'ihpix_activity_delete': custom_actions.ihpix_activity_delete,
                'ihpix_activity_bulk_delete': custom_actions.ihpix_activity_bulk_delete,
                # IHP-IX reporting & dashboard
                'ihpix_report_submit': custom_actions.ihpix_report_submit,
                'ihpix_report_autosave': custom_actions.ihpix_report_autosave,
                'ihpix_report_update': custom_actions.ihpix_report_update,
                'ihpix_report_show': custom_actions.ihpix_report_show,
                'ihpix_report_delete': custom_actions.ihpix_report_delete,
                'ihpix_my_reports_list': custom_actions.ihpix_my_reports_list,
                'ihpix_report_review': custom_actions.ihpix_report_review,
                # IHP-IX adjuntos (publicaciones, webinars, eventos, datos)
                'ihpix_activity_link_list': custom_actions.ihpix_activity_link_list,
                'ihpix_activity_link_create': custom_actions.ihpix_activity_link_create,
                'ihpix_activity_link_delete': custom_actions.ihpix_activity_link_delete,
                'ihpix_link_search': custom_actions.ihpix_link_search,
                'ihpix_publication_create': custom_actions.ihpix_publication_create,
                'ihpix_resource_create': ihpix_resources.create,
                'ihpix_course_propose': custom_actions.ihpix_course_propose,
                # IHP-IX descubribilidad / analítica
                'ihpix_contributor_list': custom_actions.ihpix_contributor_list,
                'ihpix_country_summary_recompute': custom_actions.ihpix_country_summary_recompute,
                # IHP-IX working groups (piloto)
                'ihpix_working_group_list': custom_actions.ihpix_working_group_list,
                'ihpix_working_group_show': custom_actions.ihpix_working_group_show,
                'ihpix_working_group_update': custom_actions.ihpix_working_group_update,
                'ihpix_working_group_join': custom_actions.ihpix_working_group_join,
                'ihpix_working_group_leave': custom_actions.ihpix_working_group_leave,
                'ihpix_working_group_member_process': custom_actions.ihpix_working_group_member_process,
                'ihpix_working_group_member_list': custom_actions.ihpix_working_group_member_list,
                'ihpix_contribution_list': custom_actions.ihpix_contribution_list,
                'ihpix_dashboard_stats': custom_actions.ihpix_dashboard_stats,
                'ihpix_progress_stats': custom_actions.ihpix_progress_stats,
                'ihpix_admin_overview_stats': custom_actions.ihpix_admin_overview_stats,
                # IHP-IX GeoJSON & country summary
                'ihpix_geojson': custom_actions.ihpix_geojson,
                'ihpix_activity_geojson': custom_actions.ihpix_activity_geojson,
                'ihpix_country_summary_list': custom_actions.ihpix_country_summary_list,
                # IHP-IX: instituciones heredadas ↔ organizaciones (admin)
                'ihpix_institution_link_list': custom_actions.ihpix_institution_link_list,
                'ihpix_institution_link': custom_actions.ihpix_institution_link,
                # Initiative requests
                'initiative_request_create': custom_actions.initiative_request_create,
                'initiative_request_list': custom_actions.initiative_request_list,
                'initiative_request_process': custom_actions.initiative_request_process,
                'initiative_request_count': custom_actions.initiative_request_count,
                # Open Learning courses
                'open_learning_course_list': custom_actions.open_learning_course_list,
                'open_learning_course_set_status': custom_actions.open_learning_course_set_status,
                'open_learning_course_set_type': custom_actions.open_learning_course_set_type,
                'open_learning_sync': custom_actions.open_learning_sync,
                'open_learning_course_search': custom_actions.open_learning_course_search,
                'open_learning_course_add': custom_actions.open_learning_course_add,
            }

        # IAuthFunctions
        def get_auth_functions(self):
            from ckanext.theme_ejemplo import ihpix_collaboration, ihpix_reporting
            from ckanext.theme_ejemplo import ihpix_groups
            return {
                **{name: custom_auth._logged_in_only for name in ihpix_groups.ACTIONS},
                **initiative_membership.AUTH,
                **initiative_hub.AUTH,  # Initiative hub
                **{name: custom_auth._logged_in_only for name in dict(ihpix_collaboration.ACTIONS, **ihpix_reporting.ACTIONS)},
                'membership_request_create': custom_auth.membership_request_create,
                'membership_request_list': custom_auth.membership_request_list,
                'membership_request_process': custom_auth.membership_request_process,
                'membership_request_count': custom_auth.membership_request_count,
                'featured_dataset_list': custom_auth.featured_dataset_list,
                'featured_dataset_add': custom_auth.featured_dataset_add,
                'featured_dataset_remove': custom_auth.featured_dataset_remove,
                'featured_publication_list': custom_auth.featured_publication_list,
                'featured_publication_create': custom_auth.featured_publication_create,
                'featured_publication_update': custom_auth.featured_publication_update,
                'featured_publication_delete': custom_auth.featured_publication_delete,
                'featured_publication_reorder': custom_auth.featured_publication_reorder,
                'featured_publication_import_legacy': custom_auth.featured_publication_import_legacy,
                'portal_card_list': custom_auth.portal_card_list,
                'portal_card_create': custom_auth.portal_card_create,
                'portal_card_update': custom_auth.portal_card_update,
                'portal_card_delete': custom_auth.portal_card_delete,
                'portal_card_reorder': custom_auth.portal_card_reorder,
                'bug_ticket_create': custom_auth.bug_ticket_create,
                'bug_ticket_list': custom_auth.bug_ticket_list,
                'bug_ticket_show': custom_auth.bug_ticket_show,
                'bug_ticket_update': custom_auth.bug_ticket_update,
                'bug_ticket_api_list': custom_auth.bug_ticket_api_list,
                'admin_user_list': custom_auth.admin_user_list,
                'admin_user_reset_password': custom_auth.admin_user_reset_password,
                'admin_user_request_password_reset': custom_auth.admin_user_request_password_reset,
                'admin_user_delete': custom_auth.admin_user_delete,
                'admin_user_purge': custom_auth.admin_user_purge,
                'admin_user_reactivate': custom_auth.admin_user_reactivate,
                'admin_user_toggle_sysadmin': custom_auth.admin_user_toggle_sysadmin,
                'admin_user_create': custom_auth.admin_user_create,
                # IHP-IX content & activities
                'ihpix_content_list': custom_auth.ihpix_content_list,
                'ihpix_content_update': custom_auth.ihpix_content_update,
                'ihpix_activity_list': custom_auth.ihpix_activity_list,
                'ihpix_activity_show': custom_auth.ihpix_activity_show,
                'ihpix_activity_create': custom_auth.ihpix_activity_create,
                'ihpix_activity_update': custom_auth.ihpix_activity_update,
                'ihpix_activity_delete': custom_auth.ihpix_activity_delete,
                'ihpix_activity_bulk_delete': custom_auth.ihpix_activity_bulk_delete,
                # IHP-IX reporting & dashboard
                'ihpix_admin_overview_stats': custom_auth.ihpix_admin_overview_stats,
                'ihpix_report_submit': custom_auth.ihpix_report_submit,
                'ihpix_report_autosave': custom_auth._logged_in_only,
                'ihpix_resource_create': custom_auth._logged_in_only,
                'ihpix_report_update': custom_auth.ihpix_report_update,
                'ihpix_report_show': custom_auth.ihpix_report_show,
                'ihpix_report_delete': custom_auth.ihpix_report_delete,
                'ihpix_my_reports_list': custom_auth.ihpix_my_reports_list,
                'ihpix_report_review': custom_auth.ihpix_report_review,
                # IHP-IX adjuntos
                'ihpix_activity_link_list': custom_auth.ihpix_activity_link_list,
                'ihpix_activity_link_create': custom_auth.ihpix_activity_link_create,
                'ihpix_activity_link_delete': custom_auth.ihpix_activity_link_delete,
                'ihpix_link_search': custom_auth.ihpix_link_search,
                'ihpix_publication_create': custom_auth.ihpix_publication_create,
                'ihpix_course_propose': custom_auth.ihpix_course_propose,
                'ihpix_contributor_list': custom_auth.ihpix_contributor_list,
                'ihpix_country_summary_recompute': custom_auth.ihpix_country_summary_recompute,
                # IHP-IX working groups (piloto)
                'ihpix_working_group_list': custom_auth.ihpix_working_group_list,
                'ihpix_working_group_show': custom_auth.ihpix_working_group_show,
                'ihpix_working_group_update': custom_auth.ihpix_working_group_update,
                'ihpix_working_group_join': custom_auth.ihpix_working_group_join,
                'ihpix_working_group_leave': custom_auth.ihpix_working_group_leave,
                'ihpix_working_group_member_process': custom_auth.ihpix_working_group_member_process,
                'ihpix_working_group_member_list': custom_auth.ihpix_working_group_member_list,
                'ihpix_contribution_list': custom_auth.ihpix_contribution_list,
                'ihpix_dashboard_stats': custom_auth.ihpix_dashboard_stats,
                'ihpix_progress_stats': custom_auth.ihpix_progress_stats,
                # IHP-IX GeoJSON & country summary
                'ihpix_geojson': custom_auth.ihpix_geojson,
                'ihpix_activity_geojson': custom_auth.ihpix_activity_geojson,
                'ihpix_country_summary_list': custom_auth.ihpix_country_summary_list,
                'ihpix_institution_link_list': custom_auth.ihpix_institution_link_list,
                'ihpix_institution_link': custom_auth.ihpix_institution_link,
                # Initiative requests
                'initiative_request_create': custom_auth.initiative_request_create,
                'initiative_request_list': custom_auth.initiative_request_list,
                'initiative_request_process': custom_auth.initiative_request_process,
                'initiative_request_count': custom_auth.initiative_request_count,
                # Open Learning courses
                'open_learning_course_list': custom_auth.open_learning_course_list,
                'open_learning_course_set_status': custom_auth.open_learning_course_set_status,
                'open_learning_course_set_type': custom_auth.open_learning_course_set_type,
                'open_learning_sync': custom_auth.open_learning_sync,
                'open_learning_course_search': custom_auth.open_learning_course_search,
                'open_learning_course_add': custom_auth.open_learning_course_add,
            }
        
        def get_commands(self):
            from ckanext.theme_ejemplo.cli import ihpix, openlearning, pageviews, ranking
            return [ihpix, openlearning, pageviews, ranking]
        
        def get_member_states_groups_list(self):
            """Obtiene los grupos de member-states como lista de tuplas (name, display_name).
            Uses a direct DB query to avoid N+1 overhead from group_show(include_groups=True).
            """
            cache_ttl = _get_cache_ttl('ckanext.theme_ejemplo.groups_cache_ttl', 300)
            now = time.time()
            if cache_ttl > 0 and _member_states_cache['data'] is not None and now < _member_states_cache['expires']:
                return _member_states_cache['data']

            try:
                from ckan import model as ckan_model
                ms_group = ckan_model.Group.get('member-states')
                if not ms_group:
                    raise toolkit.ObjectNotFound("Group 'member-states' not found")
                members = (
                    ckan_model.Session.query(ckan_model.Group.name, ckan_model.Group.title)
                    .join(ckan_model.Member, ckan_model.Member.table_id == ckan_model.Group.id)
                    .filter(
                        ckan_model.Member.group_id == ms_group.id,
                        ckan_model.Member.state == 'active',
                        ckan_model.Member.table_name == 'group',
                        ckan_model.Group.state == 'active',
                    )
                    .order_by(ckan_model.Group.title)
                    .all()
                )
                result = [(g.name, g.title or g.name) for g in members if g.name]
                log.debug(f"Member states groups found: {len(result)}")
                if cache_ttl > 0:
                    _member_states_cache['data'] = result
                    _member_states_cache['expires'] = now + cache_ttl
                return result
            except toolkit.ObjectNotFound:
                log.warning("Group 'member-states' not found")
                result = []
                if cache_ttl > 0:
                    _member_states_cache['data'] = result
                    _member_states_cache['expires'] = now + cache_ttl
                return result
            except Exception as e:
                log.error(f"Error obteniendo member-states groups: {e}")
                return _member_states_cache['data'] or []
        
        def get_initiatives_groups_list(self):
            """Obtiene los grupos de initiatives (excluyendo member-states).
            Uses a direct DB query to avoid N+1 overhead from group_list(all_fields=True).
            """
            cache_ttl = _get_cache_ttl('ckanext.theme_ejemplo.groups_cache_ttl', 300)
            now = time.time()
            if cache_ttl > 0 and _initiatives_cache['data'] is not None and now < _initiatives_cache['expires']:
                return _initiatives_cache['data']

            try:
                from ckan import model as ckan_model
                # Intentar obtener member-states group names
                member_states = self.get_member_states_groups_list()
                member_states_names = {name for name, _ in member_states}
                member_states_names.add('member-states')
                
                groups = (
                    ckan_model.Session.query(ckan_model.Group.name, ckan_model.Group.title)
                    .filter(
                        ckan_model.Group.type == 'group',
                        ckan_model.Group.state == 'active',
                        ~ckan_model.Group.name.in_(member_states_names) if member_states_names else True,
                    )
                    .order_by(ckan_model.Group.title)
                    .all()
                )
                
                initiatives = [(g.name, g.title or g.name) for g in groups]
                log.debug(f"Initiatives groups found: {len(initiatives)}")
                if cache_ttl > 0:
                    _initiatives_cache['data'] = initiatives
                    _initiatives_cache['expires'] = now + cache_ttl
                return initiatives
            except Exception as e:
                log.error(f"Error obteniendo initiatives groups: {e}")
                return _initiatives_cache['data'] or []
        
        def get_latest_courses(self):
            """Cursos para la home, desde la caché curada en BD.

            La llamada a la API externa vive en openlearning.py (sync lazy
            con TTL propio). Aquí solo se lee la BD (cursos aprobados y
            disponibles) con un micro-caché en memoria para no consultar
            en cada request de la home.
            """
            if plugins.plugin_loaded('learning'):
                from ckanext.learning.helpers import latest_courses
                return latest_courses()
            cache_ttl = _get_cache_ttl('ckanext.theme_ejemplo.courses_cache_ttl', 600)
            now = time.time()
            if cache_ttl > 0 and _courses_cache['data'] is not None and now < _courses_cache['expires']:
                return _courses_cache['data']

            try:
                from ckanext.theme_ejemplo import openlearning
                openlearning.maybe_sync_courses()
                courses = membership_model.OpenLearningCourse.get_public(limit=8)
                result = [course.as_dict() for course in courses]
            except Exception as e:
                log.error(f"Error inesperado al obtener cursos: {e}")
                result = _courses_cache['data'] or []

            if cache_ttl > 0:
                _courses_cache['data'] = result
                _courses_cache['expires'] = now + cache_ttl
            return result

        def get_recently_added(self, item_type='dataset', limit=5):
            """Returns recently created datasets or documents, with TTL cache."""
            if item_type == 'documents':
                cache = _recently_added_documents_cache
            else:
                cache = _recently_added_datasets_cache

            cache_ttl = _get_cache_ttl('ckanext.theme_ejemplo.recently_added_cache_ttl', 300)
            now = time.time()
            if cache_ttl > 0 and cache['data'] is not None and now < cache['expires']:
                return cache['data']

            try:
                result = toolkit.get_action('package_search')(
                    {'ignore_auth': True},
                    {
                        'fq': 'type:{}'.format(item_type),
                        'sort': 'metadata_created desc',
                        'rows': limit,
                    }
                )
                items = result.get('results', [])
            except Exception as e:
                log.error('Error getting recently added %s: %s', item_type, e)
                items = cache['data'] or []

            if cache_ttl > 0:
                cache['data'] = items
                cache['expires'] = now + cache_ttl
            return items

        def _get_home_cache_ttl(self):
            try:
                return max(0, toolkit.asint(toolkit.config.get('ckanext.theme_ejemplo.home_cache_ttl', 300)))
            except Exception:
                return 300


        def get_featured_datasets(self):
            """Mejorado con mejor manejo de errores y logging"""
            try:
                data_dict = {
                    'fq': 'tags:FeaturedDataset',  # Filtro por el tag 'FeaturedDataset'
                    'rows': 12  # Número de resultados que deseas obtener, ajusta según necesidad
                }
                search_result = toolkit.get_action('package_search')(None, data_dict)
                return search_result.get('results', [])
            except Exception as e:
                log.error(f"Error getting featured datasets: {e}")
                return []  # Retornar lista vacía en lugar de abortar
                
        def _get_featured_datasets_filtered_uncached(self, tag, user):
            try:
                if not user:
                    return []

                # Construir la consulta para buscar datasets destacados
                query = '( followers:yes AND tags:{tag} ) OR ( tags:{tag} AND creator_user_id:{user} )'.format(
                    tag=tag, user=user
                )

                data_dict = {
                    'q': query,
                    'rows': 12  # Ajustar según sea necesario para obtener todos los datasets destacados
                }
                search_result = toolkit.get_action('package_search')(None, data_dict)

                # Limitar la cantidad de resultados a devolver
                return search_result.get('results', [])
            except Exception as e:
                log.error(f'Error in get_featured_datasets_filtered: {e}')
                return []

        @lru_cache(maxsize=64)
        def _get_featured_datasets_filtered_cached(self, tag, user, cache_buster):
            return self._get_featured_datasets_filtered_uncached(tag, user)

        def get_featured_datasets_filtered(self, tag='FeaturedDataset', user=None):
            """Mejorado con cache TTL configurable"""
            cache_ttl = self._get_home_cache_ttl()
            if cache_ttl <= 0:
                return self._get_featured_datasets_filtered_uncached(tag, user)
            cache_buster = int(time.time() / cache_ttl)
            return self._get_featured_datasets_filtered_cached(tag, user, cache_buster)

        def _get_site_statistics_uncached(self):
            stats = {}
            stats['dataset_count'] = toolkit.get_action('package_search')({}, {'rows': 1}).get('count', 0)
            stats['group_count'] = len(toolkit.get_action('group_list')({}, {}))
            stats['organization_count'] = len(toolkit.get_action('organization_list')({}, {}))

            # Conteo de datasets sin incluir documentos (publicaciones)
            try:
                stats['dataset_only_count'] = toolkit.get_action('package_search')(
                    {}, {'fq': '-type:documents -type:learning', 'rows': 0}
                ).get('count', 0)
            except Exception as e:
                log.warning(f"Error counting dataset-only items: {e}")
                stats['dataset_only_count'] = stats['dataset_count']

            # Conteo de documentos / publicaciones
            try:
                stats['document_count'] = toolkit.get_action('package_search')(
                    {}, {'fq': '+type:documents', 'rows': 0}
                ).get('count', 0)
            except Exception as e:
                log.warning(f"Error counting documents: {e}")
                stats['document_count'] = 0

            # Conteo de initiatives (grupos que no son member-states)
            try:
                initiatives = self.get_initiatives_groups_list() or []
                stats['initiative_count'] = len(initiatives)
            except Exception as e:
                log.warning(f"Error counting initiatives: {e}")
                stats['initiative_count'] = 0

            # Conteo de member states
            try:
                member_states = self.get_member_states_groups_list() or []
                stats['member_state_count'] = len(member_states)
            except Exception as e:
                log.warning(f"Error counting member states: {e}")
                stats['member_state_count'] = 0

            # Usuarios activos. COUNT(*) directo: user_list monta una subquery
            # de paquetes por usuario y devuelve la lista entera.
            try:
                from ckan import model as ckan_model
                site_user = toolkit.config.get('ckan.site_id') or ''
                stats['user_count'] = ckan_model.Session.query(
                    ckan_model.User
                ).filter(
                    ckan_model.User.state == 'active',
                    ckan_model.User.name.notin_(
                        ('default', 'harvest', site_user)),
                ).count()
            except Exception as e:
                log.warning(f"Error counting users: {e}")
                stats['user_count'] = 0

            # Noticias, eventos y publicaciones de la Water Family (páginas de
            # ckanext-pages aprobadas y públicas). Ojo: 'document_count' cuenta
            # datasets de tipo documents, que es otra cosa.
            counts = {}
            try:
                from ckanext.pages.plugin import get_published_page_counts
                counts = get_published_page_counts() or {}
            except Exception as e:
                log.warning(f"Error counting water family pages: {e}")
            stats['news_count'] = counts.get('water-news', 0)
            stats['event_count'] = counts.get('water-events', 0)
            stats['publication_count'] = counts.get('water-publications', 0)

            return stats

        @lru_cache(maxsize=16)
        def _get_site_statistics_cached(self, cache_buster):
            return self._get_site_statistics_uncached()

        def get_site_statistics_cached(self):
            cache_ttl = self._get_home_cache_ttl()
            if cache_ttl <= 0:
                return self._get_site_statistics_uncached()
            cache_buster = int(time.time() / cache_ttl)
            return self._get_site_statistics_cached(cache_buster)

        def get_organization_image_by_name(self, dataset_name):
            """
            Mejorado con:
            - Cache para evitar llamadas repetidas
            - Mejor manejo de errores
            - Validación de entrada
            """
            if not dataset_name:
                return None
                
            # Verificar cache
            if dataset_name in self._organization_cache:
                return self._organization_cache[dataset_name]
                
            try:
                # Obtener el dataset por nombre
                dataset = toolkit.get_action('package_show')(None, {'id': dataset_name})
                
                if not dataset or 'organization' not in dataset or not dataset['organization']:
                    self._organization_cache[dataset_name] = None
                    return None
                
                org_id = dataset['organization']['id']
                
                # Obtener la organización por ID
                organization = toolkit.get_action('organization_show')(None, {'id': org_id})
                
                image_url = organization.get('image_display_url') if organization else None
                
                # Guardar en cache
                self._organization_cache[dataset_name] = image_url
                return image_url
                
            except toolkit.ObjectNotFound:
                log.warning(f"Dataset or organization not found: {dataset_name}")
                self._organization_cache[dataset_name] = None
                return None
            except Exception as e:
                log.error(f"Error getting organization image for {dataset_name}: {e}")
                return None
