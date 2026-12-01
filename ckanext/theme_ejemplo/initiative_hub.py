# =============================================================================
# Initiative hub: formato nuevo de página de iniciativa (común, opt-in).
#
# Una iniciativa con página completa (initiative.py, tabla initiative_page)
# pasa al formato nuevo cuando details['hub']['enabled'] es verdadero. El
# formato añade:
#   - una portada de una sola página con cifras calculadas y un dashboard de
#     "Working locations and activities" (mapa, filtros, gráficos, panel de país);
#   - las pestañas Activities y Partners;
#   - una nómina de asociados (personas con rol), sitios de trabajo y un
#     registro de actividades conectado con IHP-IX;
#   - un panel de administración para los admin de la iniciativa.
#
# Este módulo reúne los datos de las páginas, los permisos, las escrituras y
# la carga repetible (initiative_hub_import). Las reglas puras están en
# initiative_hub_rules.py, las tablas en initiative_hub_store.py y las rutas
# en initiative_hub_views.py. En los ficheros existentes solo se añaden
# líneas marcadas con "Initiative hub". Ver docs/obsidian-vault/Initiative hub.md.
# =============================================================================
import datetime
import json
import logging

import ckan.model as model
import ckan.plugins.toolkit as toolkit
from ckan.common import current_user
from flask import g
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ckanext.theme_ejemplo import initiative
from ckanext.theme_ejemplo import initiative_hub_rules as R
from ckanext.theme_ejemplo import initiative_hub_store as S

log = logging.getLogger(__name__)
_ = toolkit._

# Mismo formato que GROUP_LANDINGS (ai_water.py) y GENERIC_LANDING (initiative.py).
HUB_LANDING = {
    'overview': 'initiative/hub/landing.html',
    'header': 'initiative/hub/snippets/header.html',
    'credit': 'initiative/hub/snippets/credit.html',
    'intros': {},
    'replace': {
        'theme_ejemplo.initiative_hub_activities': 'initiative/hub/activities.html',
        'theme_ejemplo.initiative_hub_partners': 'initiative/hub/partners.html',
    },
}


def init_db():
    S.init_db()


def _request_cache(name):
    """Diccionario por petición (flask.g). Fuera de una petición (tests,
    tareas) devuelve uno nuevo cada vez: nada se queda en memoria."""
    try:
        cache = getattr(g, name, None)
        if cache is None:
            cache = {}
            setattr(g, name, cache)
        return cache
    except RuntimeError:
        return {}


# --------------------------------------------------------------------------
# Formato activo y permisos
# --------------------------------------------------------------------------
def hub_of(page):
    return R.clean_hub(((page or {}).get('details') or {}).get('hub'))


def landing_conf(page):
    """Configuración de la portada si la página usa el formato nuevo."""
    hub = hub_of(page)
    if not hub['enabled']:
        return None
    conf = dict(HUB_LANDING)
    conf['initiative'] = True
    conf['hub'] = True
    conf['root_class'] = 'inh'
    conf['root_style'] = '--inh-accent: %s;' % hub['accent']
    return conf


def is_hub(group_dict):
    try:
        page = initiative.page_for_group(group_dict)
    except Exception:
        return False
    return bool(page and hub_of(page)['enabled'])


def _user():
    if current_user and getattr(current_user, 'is_authenticated', False):
        return current_user
    return None


def can_manage(group_dict, user=None):
    """Admin de la iniciativa (o sysadmin): puede modificar página, nómina,
    sitios, socios y actividades."""
    user = user or _user()
    if not user or not group_dict or not initiative.is_initiative(group_dict):
        return False
    try:
        toolkit.check_access('group_update', {'user': user.name}, {'id': group_dict['id']})
        return True
    except toolkit.NotAuthorized:
        return False


def membership(group_id, user_id):
    row = model.Session.query(model.Member).filter_by(
        group_id=group_id, table_id=user_id, table_name='user', state='active').first()
    return row.capacity if row else None


def can_contribute(group_dict, user=None):
    """Asociado con cuenta: miembro del grupo CKAN con cualquier capacidad."""
    user = user or _user()
    if not user or not group_dict:
        return False
    return bool(getattr(user, 'sysadmin', False) or membership(group_dict['id'], user.id))


def _require_manage(group_dict):
    if not can_manage(group_dict):
        raise toolkit.NotAuthorized(_('Only the initiative administrators can change this.'))


def _actor_name():
    user = _user()
    return user.name if user else ''


def group_or_404(name):
    try:
        group = toolkit.get_action('group_show')(
            {'ignore_auth': True}, {'id': name, 'include_datasets': False, 'include_users': False})
    except toolkit.ObjectNotFound:
        return None
    if not initiative.is_initiative(group):
        return None
    return group


# --------------------------------------------------------------------------
# Países (Member States)
# --------------------------------------------------------------------------
def _group_url(name):
    try:
        return toolkit.url_for('group.read', id=name)
    except Exception:
        return '/group/%s' % name


def _is_member_state(slug):
    """Consulta directa, sin capturar errores ni tocar la transacción: la usan
    las escrituras que se ejecutan dentro de una transacción ajena."""
    if not slug:
        return False
    parent = model.Group.get('member-states')
    if not parent:
        return False
    return bool(model.Session.query(model.Member.id).join(
        model.Group, model.Group.id == model.Member.table_id).filter(
        model.Member.group_id == parent.id, model.Member.table_name == 'group',
        model.Member.state == 'active', model.Group.name == slug,
        model.Group.state == 'active').first())


def country_catalog():
    """{slug: {'title', 'image', 'url'}} de los Member States (una consulta)."""
    cache = _request_cache('_inh_countries')
    if cache:
        return cache
    try:
        parent = model.Group.get('member-states')
        if parent:
            rows = (model.Session.query(model.Group.name, model.Group.title, model.Group.image_url)
                    .join(model.Member, model.Member.table_id == model.Group.id)
                    .filter(model.Member.group_id == parent.id, model.Member.state == 'active',
                            model.Member.table_name == 'group', model.Group.state == 'active')
                    .all())
            for name, title, image in rows:
                image = image or ''
                if image and not image.startswith(('http', '/')):
                    image = '/uploads/group/' + image
                cache[name] = {'title': title or name, 'image': image, 'url': _group_url(name)}
    except Exception as e:
        log.warning('initiative hub: member states unavailable: %s', e)
        model.Session.rollback()
    return cache


def country_choices():
    return sorted(((slug, info['title']) for slug, info in country_catalog().items()), key=lambda c: c[1])


def _ihpix_coords(slug):
    """Centro del país según los resúmenes de IHP-IX (None si no lo tienen)."""
    try:
        from ckanext.theme_ejemplo import actions, ihpix_stats
        entry = actions._ihpix_country_index().get(ihpix_stats._key(slug))
        if entry and entry.get('lat') is not None and entry.get('lon') is not None:
            return entry['lat'], entry['lon']
    except Exception as e:
        log.debug('initiative hub: no IHP-IX coordinates for %s: %s', slug, e)
    return None, None


def countries_of(details, hub):
    """Países de la iniciativa, en el orden guardado, con título, imagen,
    coordenadas y nota. La lista es la del bloque hub; si está vacía, la del
    cuestionario (details.member_states)."""
    catalog = country_catalog()
    entries = hub['countries'] or [{'slug': s, 'note': '', 'link_label': '', 'link_url': '',
                                    'lat': None, 'lon': None} for s in details.get('member_states') or []]
    out = []
    for entry in entries:
        info = catalog.get(entry['slug'])
        if not info:
            continue
        lat, lon = entry.get('lat'), entry.get('lon')
        if lat is None or lon is None:
            lat, lon = _ihpix_coords(entry['slug'])
        out.append(dict(entry, title=info['title'], image=info['image'], url=info['url'], lat=lat, lon=lon))
    return out


# --------------------------------------------------------------------------
# Actividades: registros propios y punteros a IHP-IX
# --------------------------------------------------------------------------
def _ihpix_activities(ids):
    if not ids:
        return {}
    try:
        from ckanext.theme_ejemplo.model import IhpixActivity
        rows = model.Session.query(IhpixActivity).filter(IhpixActivity.id.in_(list(ids))).all()
    except Exception as e:
        log.warning('initiative hub: IHP-IX activities unavailable: %s', e)
        model.Session.rollback()
        return {}
    out = {}
    for row in rows:
        data = row.as_dict()
        states = data.get('member_states') or []
        if isinstance(states, str):
            try:
                states = json.loads(states or '[]')
            except ValueError:
                states = []
        data['member_states'] = states if isinstance(states, list) else []
        out[row.id] = data
    return out


def _ihpix_url(activity_id):
    try:
        return toolkit.url_for('theme_ejemplo.ihpix_activity_detail', id=activity_id)
    except Exception:
        return '/ihpix/activities/%s' % activity_id


def public_activities(group_id):
    """Actividades visibles en público, ya ordenadas: registros propios
    públicos y punteros públicos a actividades IHP-IX publicadas."""
    rows = S.rows('activity', group_id)
    ihpix = _ihpix_activities([r['ihpix_activity_id'] for r in rows if r['ihpix_activity_id']])
    out = []
    for row in rows:
        linked = ihpix.get(row['ihpix_activity_id']) if row['ihpix_activity_id'] else None
        shown = R.display_activity(row, linked, _ihpix_url(row['ihpix_activity_id']) if linked else '')
        if shown:
            out.append(shown)
    return R.sort_activities(out)


def managed_activities(group_id):
    """Todas las filas del registro, para el panel del admin."""
    rows = S.rows('activity', group_id)
    ihpix = _ihpix_activities([r['ihpix_activity_id'] for r in rows if r['ihpix_activity_id']])
    out = []
    for row in rows:
        linked = ihpix.get(row['ihpix_activity_id']) if row['ihpix_activity_id'] else None
        item = dict(row)
        if row['ihpix_activity_id']:
            item['origin'] = 'ihpix'
            item['ihpix_status'] = linked.get('status') if linked else 'missing'
            item['title'] = linked.get('title') if linked else _('(activity no longer available)')
            item['derived_type'] = R.ihpix_type(linked) if linked else 'other'
            item['ihpix_url'] = _ihpix_url(row['ihpix_activity_id']) if linked else ''
        else:
            item['origin'] = 'own'
        item['visible'] = bool(R.display_activity(row, linked))
        out.append(item)
    return out


def _member_groups(user):
    return (model.Session.query(model.Group.id, model.Group.name, model.Group.title)
            .join(model.Member, model.Member.group_id == model.Group.id)
            .filter(model.Member.table_id == user.id, model.Member.table_name == 'user',
                    model.Member.state == 'active', model.Group.state == 'active',
                    model.Group.is_organization == False,  # noqa: E712
                    model.Group.type == 'group').all())


def initiatives_for_user(user, strict=False):
    """Iniciativas con el formato nuevo donde el usuario puede reportar
    actividades IHP-IX: es admin o miembro del grupo. [(name, title)]

    Con `strict` no captura errores ni hace rollback: es el modo de las
    escrituras que corren dentro de una transacción ajena (el guardado de un
    reporte IHP-IX), donde un rollback silencioso perdería el reporte."""
    if not user:
        return []
    if strict:
        rows = _member_groups(user)
    else:
        try:
            rows = _member_groups(user)
        except Exception as e:
            log.warning('initiative hub: memberships unavailable: %s', e)
            model.Session.rollback()
            return []
    out = []
    for group_id, name, title in rows:
        if strict:
            if name == 'member-states' or _is_member_state(name):
                continue
            page = initiative.get_page_by_group(group_id)
            enabled = bool(page and hub_of(page)['enabled'])
        else:
            group = {'id': group_id, 'name': name, 'type': 'group', 'is_organization': False}
            enabled = initiative.is_initiative(group) and is_hub(group)
        if enabled:
            out.append((name, title or name))
    return sorted(out, key=lambda item: item[1].lower())


def report_links(activity_id):
    """Para el formulario IHP-IX: {name: public} de las iniciativas a las que
    ya está enlazado un reporte."""
    out = {}
    if not activity_id:
        return out
    try:
        for link in S.links_for_activity(activity_id):
            group = model.Group.get(link['group_id'])
            if group and group.state == 'active':
                out[group.name] = bool(link['public'])
    except Exception as e:
        log.warning('initiative hub: report links unavailable: %s', e)
        model.Session.rollback()
    return out


def sync_report_links(activity, data, user):
    """Llamado por ihpix_service.save (sin commit): deja los punteros del
    reporte como indica el formulario.

    data['initiatives']        nombres de iniciativa elegidos (lista o texto)
    data['initiative_public']  mostrar en la página pública de la iniciativa

    Solo actúa si el formulario envía el campo (data['initiatives_present']),
    para que el autoguardado y la importación masiva no borren enlaces. El
    autor solo puede enlazar iniciativas donde es admin o miembro; los
    enlaces a otras iniciativas (puestos por sus admins) no se tocan.
    """
    if not data.get('initiatives_present'):
        return
    S.init_db()
    wanted = data.get('initiatives') or []
    if isinstance(wanted, str):
        wanted = [wanted]
    wanted = {R.slug(name) for name in wanted if R.slug(name)}
    public = data.get('initiative_public')
    if isinstance(public, (list, tuple)):  # el autoguardado envía las casillas como listas
        public = public[0] if public else ''
    public = R.boolean(public)
    allowed = dict(initiatives_for_user(user, strict=True))
    existing = {link['group_id']: link for link in S.links_for_activity(activity.id)}
    for name in allowed:
        group = model.Group.get(name)
        if not group:
            continue
        link = existing.get(group.id)
        if name in wanted:
            if link:
                if bool(link['public']) != public:
                    S.update('activity', link['id'], {'public': public}, user.name)
            else:
                S.insert('activity', group.id, {
                    'ihpix_activity_id': activity.id, 'public': public, 'added_by': user.id}, user.name)
        elif link and link.get('added_by') == user.id:
            S.delete('activity', link['id'], group.id)


def initiative_chips(activity_id):
    """Iniciativas que muestran en público una actividad IHP-IX publicada:
    [{'name', 'title', 'url'}] para la ficha de la actividad."""
    out = []
    try:
        for link in S.links_for_activity(activity_id):
            if not link['public']:
                continue
            group = model.Group.get(link['group_id'])
            if group and group.state == 'active':
                out.append({'name': group.name, 'title': group.title or group.name,
                            'url': toolkit.url_for('group.read', id=group.name)})
    except Exception as e:
        log.warning('initiative hub: initiative chips unavailable: %s', e)
        model.Session.rollback()
    return out


def linked_ihpix_ids(group_id):
    """Ids de actividades IHP-IX enlazadas a la iniciativa (pestaña IHP-IX)."""
    try:
        return S.linked_activity_ids(group_id)
    except Exception as e:
        log.warning('initiative hub: linked activities unavailable: %s', e)
        model.Session.rollback()
        return []


def linked_published(ids, priority_area='', output='', q='', biennium='', limit=20, offset=0):
    """Actividades IHP-IX publicadas de una lista de ids, con los filtros de
    la pestaña IHP-IX del grupo. Devuelve (filas, total)."""
    try:
        from ckanext.theme_ejemplo.model import IhpixActivity
        query = model.Session.query(IhpixActivity).filter(
            IhpixActivity.id.in_(list(ids)), IhpixActivity.status == 'published')
        if priority_area:
            query = query.filter(IhpixActivity.priority_area == priority_area)
        if output:
            query = query.filter(IhpixActivity.output == output)
        if biennium:
            query = query.filter(IhpixActivity.biennium == biennium)
        if q:
            query = query.filter(IhpixActivity.title.ilike('%' + R.text(q, 120) + '%'))
        total = query.count()
        rows = query.order_by(IhpixActivity.start_date.desc().nullslast()).offset(offset).limit(limit).all()
        return rows, total
    except Exception as e:
        log.warning('initiative hub: linked activities query failed: %s', e)
        model.Session.rollback()
        return [], 0


def search_ihpix(query, group_id, limit=20):
    """Actividades IHP-IX publicadas que el admin puede adjuntar."""
    query = R.text(query, 120)
    if len(query) < 2:
        return []
    try:
        from ckanext.theme_ejemplo.model import IhpixActivity
        linked = set(S.linked_activity_ids(group_id))
        rows = (model.Session.query(IhpixActivity)
                .filter(IhpixActivity.status == 'published', IhpixActivity.title.ilike('%' + query + '%'))
                .order_by(IhpixActivity.start_date.desc().nullslast()).limit(limit * 2).all())
    except Exception as e:
        log.warning('initiative hub: IHP-IX search failed: %s', e)
        model.Session.rollback()
        return []
    out = []
    for row in rows:
        if row.id in linked:
            continue
        out.append({'id': row.id, 'title': row.title,
                    'when': str(row.start_date or '')[:10], 'institution': row.institution or '',
                    'url': _ihpix_url(row.id)})
    return out[:limit]


# --------------------------------------------------------------------------
# Contenido de la iniciativa para las secciones
# --------------------------------------------------------------------------
def _search(fq, rows, sort='metadata_modified desc'):
    try:
        # ext_initiative_hub: en /group/<name> el tema quita los documentos de
        # toda búsqueda (plugin.before_dataset_search); estas eligen sus tipos.
        return toolkit.get_action('package_search')(
            {'ignore_auth': True}, {'fq': fq, 'rows': rows, 'sort': sort,
                                    'extras': R.hub_search_extras()})
    except Exception as e:
        log.warning('initiative hub: package_search failed (%s): %s', fq, e)
        return {'count': 0, 'results': []}


def _authors(package):
    raw = package.get('authors_json')
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    names = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = item.get('name') or ' '.join(
                    x for x in (item.get('family_name') or item.get('familyName'),
                                item.get('given_name') or item.get('givenName')) if x)
            else:
                name = str(item)
            if name:
                names.append(name.strip())
    return '; '.join(names) or (package.get('author') or '')


def _publications(group_name, catalog):
    result = _search('groups:"%s" +type:documents' % group_name, 200)
    out = []
    for package in result.get('results', []):
        areas = [catalog[grp['name']]['title'] for grp in package.get('groups') or []
                 if grp.get('name') in catalog]
        link = ''
        for resource in package.get('resources') or []:
            if resource.get('url'):
                link = resource['url']
                break
        title = package.get('title') or package.get('name')
        translated = package.get('title_translated')
        if isinstance(translated, dict):
            title = translated.get('en') or next((v for v in translated.values() if v), title)
        year = str(package.get('publication_year') or '')[:4]
        out.append({
            'name': package['name'], 'title': title, 'year': year,
            'authors': _authors(package), 'venue': package.get('publisher_name') or '',
            'areas': areas or [_('Regional')], 'link': link,
            'url': toolkit.url_for('documents.read', id=package['name']) if _has_endpoint('documents.read')
            else '/documents/' + package['name'],
        })
    out.sort(key=lambda p: (p['year'] or '0000', p['title']), reverse=True)
    area_names = []
    for publication in out:
        for area in publication['areas']:
            if area not in area_names:
                area_names.append(area)
    return out, result.get('count', len(out)), sorted(area_names)


def _has_endpoint(name):
    try:
        from flask import current_app
        return name in current_app.view_functions
    except Exception:
        return False


def _events(group_name):
    from ckanext.theme_ejemplo.controller import _get_pages_by_initiative
    today = datetime.date.today().isoformat()
    upcoming, past = [], []
    for page in _get_pages_by_initiative(group_name, page_type='water-events') or []:
        start = str(page.get('publish_date') or '')[:10]
        end = str(page.get('event_end_date') or '')[:10]
        item = {
            'title': page.get('title') or '', 'name': page.get('name') or '',
            'url': '/water-events/%s' % page.get('name'),
            'start': start, 'end': end, 'year': start[:4],
            'when': R._period(start, end if end > start else ''),
            'location': page.get('location') or '', 'tag': page.get('subtitle') or '',
            'summary': page.get('excerpt') or '',
        }
        (upcoming if (end or start) >= today else past).append(item)
    upcoming.sort(key=lambda e: e['start'])
    past.sort(key=lambda e: e['start'], reverse=True)
    return upcoming, past


def _news(group_name):
    from ckanext.theme_ejemplo.controller import _get_pages_by_initiative
    out = []
    for page in _get_pages_by_initiative(group_name, page_type='water-news') or []:
        out.append({'title': page.get('title') or '', 'url': '/water-news/%s' % page.get('name'),
                    'date': str(page.get('publish_date') or page.get('created') or '')[:10],
                    'summary': page.get('excerpt') or '', 'image': page.get('header_image') or ''})
    out.sort(key=lambda n: n['date'], reverse=True)
    return out


def _stories(group_id):
    from ckanext.theme_ejemplo.controller import _get_data_stories_by_group
    try:
        return _get_data_stories_by_group(group_id, limit=3) or []
    except Exception as e:
        log.warning('initiative hub: data stories unavailable: %s', e)
        return []


def _learning(group_id, limit=6):
    """Materiales de Learning enlazados a la iniciativa (ckanext-learning,
    tabla learning_relation). Lista vacía si la extensión no está."""
    if not initiative._table_exists('learning_relation'):
        return []
    try:
        rows = model.Session.execute(text(
            "SELECT p.name, p.title, p.notes FROM learning_relation r "
            "JOIN package p ON p.id = r.package_id "
            "WHERE r.predicate = 'part_of_initiative' AND r.target_kind = 'group' "
            "  AND r.target_id = :gid AND p.state = 'active' AND p.private = false "
            "ORDER BY p.metadata_modified DESC LIMIT :n"), {'gid': group_id, 'n': limit}).fetchall()
    except Exception as e:
        log.warning('initiative hub: learning items unavailable: %s', e)
        model.Session.rollback()
        return []
    out = []
    for name, title, notes in rows:
        url = toolkit.url_for('learning.read', id=name) if _has_endpoint('learning.read') else '/learning/' + name
        out.append({'title': title or name, 'summary': notes or '', 'url': url})
    return out


def _join_state(group_dict):
    """Estado del "request to join" para el visitante actual."""
    from ckanext.theme_ejemplo import initiative_membership as service
    state = {'enabled': False, 'status': 'off', 'url': '', 'login_url': '', 'review_url': '', 'pending_count': 0}
    try:
        if not service.enabled():
            return state
    except Exception:
        return state
    state['enabled'] = True
    state['url'] = toolkit.url_for('theme_ejemplo.request_initiative_membership', name=group_dict['name'])
    state['login_url'] = toolkit.url_for('user.login', came_from=state['url'])
    state['review_url'] = toolkit.url_for('theme_ejemplo.initiative_membership_requests', name=group_dict['name'])
    user = _user()
    if not user:
        state['status'] = 'anonymous'
        return state
    capacity = membership(group_dict['id'], user.id)
    if getattr(user, 'sysadmin', False) or capacity == 'admin':
        state['status'] = 'admin'
        try:
            state['pending_count'] = service.pending_for_group(group_dict['id'])
        except Exception:
            model.Session.rollback()
    elif service.has_pending(group_dict['id'], user.id):
        state['status'] = 'pending'
    elif capacity:
        state['status'] = 'member'
    else:
        state['status'] = 'available'
    return state


def _associates(group_id, catalog, countries):
    people = [p for p in S.rows('associate', group_id) if p['public']]
    people = R.sort_associates(people)
    shown = []
    for person in people:
        shown.append({
            'name': person['name'], 'role': person['role'], 'initials': R.initials(person['name']),
            'country': person['country'],
            'country_title': (catalog.get(person['country']) or {}).get('title', ''),
            'organization': person['organization'],
        })
    roles = {p['role'] for p in people}
    represented = {p['country'] for p in people if p['role'] == 'national_representative'}
    missing = [c['title'] for c in countries if c['slug'] not in represented]
    return shown, {
        'coordinator': 'coordinator' not in roles,
        'vice_coordinator': 'vice_coordinator' not in roles,
        'countries': missing,
    }


# --------------------------------------------------------------------------
# Datos de página
# --------------------------------------------------------------------------
def page_data(group_dict):
    """Todo lo que necesitan la portada, Activities y Partners. Se calcula una
    vez por petición."""
    cache = _request_cache('_inh_pages')
    if group_dict['id'] in cache:
        return cache[group_dict['id']]

    S.init_db()
    name, gid = group_dict['name'], group_dict['id']
    ini = initiative.initiative_data(group_dict)
    details = ini['details']
    hub = hub_of(ini['page'])
    catalog = country_catalog()
    countries = countries_of(details, hub)

    activities = public_activities(gid)
    sites = S.rows('site', gid)
    people_all = [p for p in S.rows('associate', gid) if p['public']]
    dashboard = R.build_dashboard(countries, people_all, sites, activities)
    associates, vacancies = _associates(gid, catalog, countries)

    datasets = _search('groups:"%s" -type:documents -type:learning' % name, 6)
    publications, publications_count, areas = _publications(name, catalog)
    upcoming, past = _events(name)
    news = _news(name)

    type_labels = {code: _(label) for code, label in R.ACTIVITY_TYPES}
    role_labels = {code: _(label) for code, label in R.ROLES}
    kind_labels = {code: _(label) for code, label in R.SITE_KINDS}
    report_url = toolkit.url_for('theme_ejemplo.ihpix_report', initiative=name) if _has_endpoint(
        'theme_ejemplo.ihpix_report') else '/ihpix/report?initiative=' + name

    data = {
        'ini': ini, 'hub': hub, 'details': details,
        'short_name': ini['short_name'],
        'title': ini['title1'], 'title_accent': ini['title2'],
        'summary': details['tagline'] or group_dict.get('description') or '',
        'eyebrow': details['eyebrow'] or hub['region'],
        'hero_image': ini['images']['hero'],
        'about': {
            'title': details['why_title'] or _('About'),
            'paragraphs': R.paragraphs(details['why_text'] or group_dict.get('description') or ''),
            'image': ini['images']['support'],
            'cards': [o for o in ini['objectives'] if o.get('title')],
        },
        'countries': countries,
        'dashboard': dashboard,
        'activities': activities,
        'type_labels': type_labels, 'role_labels': role_labels, 'kind_labels': kind_labels,
        'stats': [
            {'value': len(activities), 'label': _('Public activities'), 'href': '#locations'},
            {'value': datasets.get('count', 0), 'label': _('Datasets'), 'href': '#datasets'},
            {'value': len(news), 'label': _('News'), 'href': '#news'},
            {'value': publications_count, 'label': _('Publications'), 'href': '#publications'},
            {'value': dashboard['kpis']['representatives'], 'label': _('Named representatives'), 'href': '#members'},
        ],
        'datasets': datasets.get('results', []), 'datasets_count': datasets.get('count', 0),
        'stories': _stories(gid),
        'events_upcoming': upcoming, 'events_past': past,
        'news': news[:3], 'news_count': len(news),
        'publications': publications, 'publications_count': publications_count,
        'publication_areas': areas,
        'learning': _learning(gid),
        'associates': associates, 'vacancies': vacancies,
        'join': _join_state(group_dict),
        'can_manage': can_manage(group_dict),
        'can_contribute': can_contribute(group_dict),
        'urls': {
            'home': toolkit.url_for('group.read', id=name),
            'activities': toolkit.url_for('theme_ejemplo.initiative_hub_activities', name=name),
            'partners': toolkit.url_for('theme_ejemplo.initiative_hub_partners', name=name),
            'manage': toolkit.url_for('theme_ejemplo.initiative_hub_manage', name=name),
            'datasets': toolkit.url_for('group.read', id=name) + '?q=',
            'news': toolkit.url_for('theme_ejemplo.group_news', name=name),
            'events': toolkit.url_for('theme_ejemplo.group_events', name=name),
            'publications': toolkit.url_for('theme_ejemplo.group_publications', name=name),
            'members': toolkit.url_for('theme_ejemplo.group_members', name=name),
            'stories': toolkit.url_for('theme_ejemplo.group_data_stories', name=name),
            'report': report_url,
        },
    }
    data['dashboard_json'] = dashboard_json(data)
    cache[gid] = data
    return data


def dashboard_json(data):
    """Datos y textos del dashboard para public/js/initiative-hub.js."""
    payload = dict(data['dashboard'])
    payload['labels'] = {
        'types': data['type_labels'], 'kinds': data['kind_labels'],
        'all': _('All'), 'allCountries': _('All countries'), 'allTypes': _('All types'),
        'representative': _('National representative'),
        'noRepresentative': _('Representative to be confirmed'),
        'noRepresentativeText': _('No national representative is listed yet. Members from this country '
                                  'can nominate one through the group administrators.'),
        'sites': _('Sites of work'), 'noSites': _('No sites are recorded yet for this country.'),
        'activities': _('Reported activities'),
        'noActivities': _('No public activities reported yet for this country.'),
        'showing': _('Showing {shown} of {total} public activities'),
        'noResults': _('No public activities match these filters'),
        'byType': _('Activities by type'), 'byYear': _('Activities by year'),
        'source': _('Source'), 'countryPage': _('Country page'),
        'addData': _('Add data for this country'), 'report': _('Report an activity'),
    }
    payload['urls'] = {'report': data['urls']['report'], 'addData': '/dataset/new'}
    try:
        payload['basemap'] = toolkit.h.ihpix_basemap()
    except Exception:
        payload['basemap'] = None
    return R.script_json(payload)


# --------------------------------------------------------------------------
# Escrituras del panel de administración
# --------------------------------------------------------------------------
def _commit():
    try:
        model.Session.commit()
    except IntegrityError:
        model.Session.rollback()
        raise toolkit.ValidationError({'role': [_('That position is already taken in this initiative.')]})
    except Exception:
        model.Session.rollback()
        raise


def _invalid(error):
    return toolkit.ValidationError({key: [_(m) for m in messages] for key, messages in error.errors.items()})


def _check_country(values, key='country'):
    code = values.get(key)
    if code and code not in country_catalog():
        raise toolkit.ValidationError({key: [_('Unknown country.')]})


def save_associate(group_dict, data, row_id=None):
    _require_manage(group_dict)
    S.init_db()
    try:
        values = R.clean_associate(data)
    except R.Invalid as error:
        raise _invalid(error)
    _check_country(values)
    if values['user_id']:
        user = model.User.get(values['user_id'])
        if not user or user.state != 'active':
            raise toolkit.ValidationError({'user_id': [_('That account does not exist.')]})
        values['user_id'] = user.id
    gid = group_dict['id']
    S.lock_group(gid)
    existing = S.rows('associate', gid)
    if R.conflicts_with(dict(values, id=row_id or ''), existing, ignore_id=row_id):
        model.Session.rollback()
        raise toolkit.ValidationError({'role': [_('That position is already taken in this initiative.')]})
    if row_id:
        if not S.get('associate', row_id, gid):
            model.Session.rollback()
            raise toolkit.ObjectNotFound(_('Associate not found.'))
        S.update('associate', row_id, values, _actor_name())
    else:
        if len(existing) >= R.MAX_ASSOCIATES:
            model.Session.rollback()
            raise toolkit.ValidationError({'name': [_('The roster is full.')]})
        row_id = S.insert('associate', gid, values, _actor_name())
    _commit()
    return row_id


def save_site(group_dict, data, row_id=None):
    _require_manage(group_dict)
    S.init_db()
    try:
        values = R.clean_site(data)
    except R.Invalid as error:
        raise _invalid(error)
    _check_country(values)
    gid = group_dict['id']
    if row_id:
        if not S.get('site', row_id, gid):
            raise toolkit.ObjectNotFound(_('Site not found.'))
        S.update('site', row_id, values, _actor_name())
    else:
        if len(S.rows('site', gid)) >= R.MAX_SITES:
            raise toolkit.ValidationError({'name': [_('Too many sites.')]})
        row_id = S.insert('site', gid, values, _actor_name())
    _commit()
    return row_id


def save_activity(group_dict, data, row_id=None):
    """Registro propio de la iniciativa (alta o edición)."""
    _require_manage(group_dict)
    S.init_db()
    try:
        values = R.clean_activity(data)
    except R.Invalid as error:
        raise _invalid(error)
    unknown = [c for c in values['countries'] if c not in country_catalog()]
    if unknown:
        raise toolkit.ValidationError({'countries': [_('Unknown country.')]})
    gid = group_dict['id']
    if row_id:
        row = S.get('activity', row_id, gid)
        if not row or row['ihpix_activity_id']:
            raise toolkit.ObjectNotFound(_('Activity not found.'))
        S.update('activity', row_id, values, _actor_name())
    else:
        user = _user()
        row_id = S.insert('activity', gid, dict(values, added_by=user.id if user else ''), _actor_name())
    _commit()
    return row_id


def attach_ihpix(group_dict, activity_id, public=True):
    """Un admin adjunta una actividad IHP-IX publicada."""
    _require_manage(group_dict)
    S.init_db()
    linked = _ihpix_activities([activity_id]).get(activity_id)
    if not linked or linked.get('status') != 'published':
        raise toolkit.ValidationError({'activity': [_('Only published IHP-IX activities can be added.')]})
    gid = group_dict['id']
    if activity_id in S.linked_activity_ids(gid):
        raise toolkit.ValidationError({'activity': [_('That activity is already listed.')]})
    user = _user()
    row_id = S.insert('activity', gid, {'ihpix_activity_id': activity_id, 'public': bool(public),
                                        'added_by': user.id if user else ''}, _actor_name())
    _commit()
    return row_id


def set_activity_flags(group_dict, row_id, public=None, activity_type=None):
    _require_manage(group_dict)
    row = S.get('activity', row_id, group_dict['id'])
    if not row:
        raise toolkit.ObjectNotFound(_('Activity not found.'))
    values = {}
    if public is not None:
        values['public'] = bool(public)
    if activity_type is not None:
        if activity_type and activity_type not in R.ACTIVITY_TYPE_CODES:
            raise toolkit.ValidationError({'activity_type': [_('Unknown type of activity.')]})
        values['activity_type'] = activity_type
    if values:
        S.update('activity', row_id, values, _actor_name())
        _commit()


def delete_row(group_dict, kind, row_id):
    _require_manage(group_dict)
    if not S.delete(kind, row_id, group_dict['id']):
        model.Session.rollback()
        raise toolkit.ObjectNotFound(_('Record not found.'))
    _commit()


def _page_and_details(group_dict):
    page = initiative.get_page_by_group(group_dict['id'])
    details = dict(page['details']) if page else initiative.empty_details()
    palette = page['palette'] if page and page.get('palette') else initiative.build_palette({})
    return page, details, palette


def save_hub(group_dict, changes):
    """Actualiza claves del bloque hub (formato on/off, países, socios...)."""
    _require_manage(group_dict)
    page, details, palette = _page_and_details(group_dict)
    hub = dict(R.clean_hub(details.get('hub')))
    hub.update(changes)
    hub = R.clean_hub(hub)
    unknown = [c['slug'] for c in hub['countries'] if c['slug'] not in country_catalog()]
    if unknown:
        raise toolkit.ValidationError({'countries': [_('Unknown country.')]})
    details['hub'] = hub
    details['member_states'] = [c['slug'] for c in hub['countries']] or details.get('member_states') or []
    initiative.save_page(details, palette, group_id=group_dict['id'], page_id=page['id'] if page else None)
    return hub


def add_associate_for_member(group_id, user, actor_name=''):
    """Al aprobar un "request to join": fila de la nómina para el nuevo
    miembro. No pública hasta que un admin la publique. Sin commit y sin
    capturar errores: corre dentro de la transacción de la aprobación, que
    se deshace entera si algo falla."""
    S.init_db()
    if S.associate_for_user(group_id, user.id):
        return
    profile = (user.plugin_extras or {}).get('theme_ejemplo', {}) if user.plugin_extras else {}
    country = R.slug(profile.get('country'))
    S.insert('associate', group_id, {
        'name': R.text(user.fullname or user.name, 200), 'role': 'member',
        'country': country if _is_member_state(country) else '',
        'organization': R.text(profile.get('institution'), 300),
        'email': '', 'user_id': user.id, 'public': False, 'position': 0,
    }, actor_name)


# --------------------------------------------------------------------------
# Carga repetible (API)
# --------------------------------------------------------------------------
def _keep_uploads(new, old):
    """Las imágenes de una carga llegan como 'upload:<archivo>' cuando el
    cliente no las subió en esta ejecución: se conserva la que ya había."""
    if isinstance(new, dict):
        old = old if isinstance(old, dict) else {}
        return {key: _keep_uploads(value, old.get(key)) for key, value in new.items()}
    if isinstance(new, list):
        old = old if isinstance(old, list) else []
        return [_keep_uploads(value, old[index] if index < len(old) else None)
                for index, value in enumerate(new)]
    if isinstance(new, str) and new.startswith('upload:'):
        return old if isinstance(old, str) and not old.startswith('upload:') else ''
    return new


def _upsert(kind, group_id, key, values, actor):
    current = S.by_key(kind, group_id, key)
    if current:
        S.update(kind, current['id'], values, actor)
        return 'updated'
    S.insert(kind, group_id, values, actor, key=key)
    return 'created'


def initiative_hub_import(context, data_dict):
    """Carga repetible del formato nuevo de una iniciativa (solo sysadmin).

    data_dict:
      group       nombre o id del grupo (ya existente)
      details     claves del cuestionario a fijar (tagline, eyebrow, why_text,
                  objectives, images...); el resto se conserva
      hub         bloque hub completo (enabled, countries, partners, ...)
      associates  [{key, name, role, country, organization, public, position}]
      sites       [{key, kind, name, label, country, lat, lon, note, url}]
      activities  [{key, title, activity_type, when_text, where_text,
                    countries, summary, source, ...}]  (registros propios)
      prune       True: borra las filas con clave que ya no vienen en la carga

    Cada fila se identifica por `key`: repetir la carga actualiza, no duplica.
    Las filas sin clave (creadas a mano en el panel) nunca se tocan.
    """
    toolkit.check_access('initiative_hub_import', context, data_dict)
    S.init_db()
    group = group_or_404(toolkit.get_or_bust(data_dict, 'group'))
    if not group:
        raise toolkit.ObjectNotFound(_('Initiative not found.'))
    gid = group['id']
    actor = context.get('user') or ''
    catalog = country_catalog()
    summary = {'associates': {}, 'sites': {}, 'activities': {}}
    cleaned = {'associate': [], 'site': [], 'activity': []}
    errors = {}
    for kind, plural, cleaner in (('associate', 'associates', R.clean_associate),
                                  ('site', 'sites', R.clean_site),
                                  ('activity', 'activities', R.clean_activity)):
        for index, item in enumerate(data_dict.get(plural) or []):
            key = R.text((item or {}).get('key'), 120)
            if not key:
                errors['%s[%d]' % (plural, index)] = ['A key is required.']
                continue
            try:
                values = cleaner(item)
            except R.Invalid as error:
                errors['%s[%d]' % (plural, index)] = [str(error)]
                continue
            codes = values.get('countries') if kind == 'activity' else [values.get('country')]
            if any(code and code not in catalog for code in codes):
                errors['%s[%d]' % (plural, index)] = ['Unknown country.']
                continue
            cleaned[kind].append((key, values))
    conflicts = R.roster_conflicts([values for _key, values in cleaned['associate']])
    if conflicts:
        errors['associates'] = ['Duplicated position: %s' % conflicts]
    current_page, current_details, _palette = _page_and_details(group)
    hub = None
    if data_dict.get('hub') is not None:
        hub = R.clean_hub(_keep_uploads(data_dict['hub'], current_details.get('hub')))
    if hub and any(c['slug'] not in catalog for c in hub['countries']):
        errors['hub.countries'] = ['Unknown country.']
    if errors:
        raise toolkit.ValidationError(errors)

    S.lock_group(gid)
    try:
        for kind, plural in (('associate', 'associates'), ('site', 'sites'), ('activity', 'activities')):
            keys = set()
            # Liberar antes los puestos únicos que cambian de persona.
            if kind == 'associate':
                incoming = {key for key, _values in cleaned[kind]}
                for row in S.rows(kind, gid):
                    if row['key'] and row['key'] not in incoming and data_dict.get('prune'):
                        S.delete(kind, row['id'], gid)
                model.Session.flush()
            for key, values in cleaned[kind]:
                keys.add(key)
                if kind == 'activity':
                    values = dict(values, ihpix_activity_id='')
                outcome = _upsert(kind, gid, key, values, actor)
                summary[plural][outcome] = summary[plural].get(outcome, 0) + 1
            if data_dict.get('prune'):
                for row in S.rows(kind, gid):
                    if row['key'] and row['key'] not in keys:
                        S.delete(kind, row['id'], gid)
                        summary[plural]['deleted'] = summary[plural].get('deleted', 0) + 1
        model.Session.commit()
    except IntegrityError as error:
        model.Session.rollback()
        raise toolkit.ValidationError({'import': ['Conflict with existing records: %s' % error.orig]})
    except Exception:
        model.Session.rollback()
        raise

    if hub is not None or data_dict.get('details'):
        page, details, palette = _page_and_details(group)
        incoming = _keep_uploads(data_dict.get('details') or {}, details)
        for key, value in incoming.items():
            if key in details and key not in ('hub', 'version'):
                details[key] = value
        details = initiative.normalize_details(details)
        if hub is not None:
            details['hub'] = hub
            if hub['countries']:
                details['member_states'] = [c['slug'] for c in hub['countries']]
        elif page:
            details['hub'] = page['details'].get('hub') or {}
        initiative.save_page(details, palette, group_id=gid, page_id=page['id'] if page else None)
        summary['page'] = 'updated' if page else 'created'
    return summary


def initiative_hub_upload(context, data_dict):
    """Sube una imagen para la página de una iniciativa (solo sysadmin) y
    devuelve su URL local. data_dict: filename, content (base64).

    Es el paso previo de la carga repetible: las imágenes con licencia no se
    guardan en el repositorio, las envía el cliente."""
    toolkit.check_access('initiative_hub_import', context, data_dict)
    import base64
    import binascii
    import io
    from werkzeug.datastructures import FileStorage
    name = R.text(toolkit.get_or_bust(data_dict, 'filename'), 120)
    try:
        raw = base64.b64decode(toolkit.get_or_bust(data_dict, 'content'), validate=True)
    except (binascii.Error, ValueError):
        raise toolkit.ValidationError({'content': ['Not valid base64.']})
    if not raw or len(raw) > initiative.MAX_IMAGE_MB * 1024 * 1024:
        raise toolkit.ValidationError({'content': ['The image is empty or larger than %d MB.' % initiative.MAX_IMAGE_MB]})
    upload = FileStorage(stream=io.BytesIO(raw), filename=name,
                         content_type=R.text(data_dict.get('content_type'), 80) or 'application/octet-stream')
    return {'url': initiative.store_image(upload)}


@toolkit.side_effect_free
def initiative_hub_show(context, data_dict):
    """Datos públicos del formato nuevo de una iniciativa: países, nómina
    pública, sitios y actividades visibles. Sin emails ni filas privadas."""
    group = group_or_404(toolkit.get_or_bust(data_dict, 'id'))
    if not group:
        raise toolkit.ObjectNotFound(_('Initiative not found.'))
    S.init_db()
    page = initiative.page_for_group(group)
    hub = hub_of(page)
    if not hub['enabled']:
        raise toolkit.ObjectNotFound(_('Initiative not found.'))
    details = page['details']
    catalog = country_catalog()
    countries = countries_of(details, hub)
    people = [p for p in S.rows('associate', group['id']) if p['public']]
    associates, _vacancies = _associates(group['id'], catalog, countries)
    return {
        'name': group['name'], 'title': group.get('title') or group['name'],
        'dashboard': R.build_dashboard(countries, people, S.rows('site', group['id']),
                                       public_activities(group['id'])),
        'associates': associates,
        'partners': hub['partners'],
    }


def import_auth(context, data_dict):
    return {'success': False, 'msg': _('Only system administrators can import initiative content.')}


@toolkit.auth_allow_anonymous_access
def show_auth(context, data_dict):
    return {'success': True}


ACTIONS = {
    'initiative_hub_import': initiative_hub_import,
    'initiative_hub_upload': initiative_hub_upload,
    'initiative_hub_show': initiative_hub_show,
}
AUTH = {
    'initiative_hub_import': import_auth,
    'initiative_hub_upload': import_auth,
    'initiative_hub_show': show_auth,
}


def _i18n_markers():
    """Textos definidos en initiative_hub_rules.py (módulo sin CKAN): se
    listan aquí para que la extracción de traducciones los recoja."""
    return [
        _('Coordinator'), _('Vice-Coordinator'), _('National representative'), _('Member'),
        _('Meeting or workshop'), _('Training and capacity building'), _('Monitoring and research'),
        _('Other activity'), _('Monitored site'), _('Meeting or training venue'),
        _('A name is required.'), _('Unknown role.'), _('Unknown country.'),
        _('A national representative needs a country.'), _('Invalid email address.'),
        _('Unknown kind of site.'), _('Latitude must be between -90 and 90.'),
        _('Longitude must be between -180 and 180.'), _('Links must start with http://, https:// or /.'),
        _('A title is required.'), _('Unknown type of activity.'), _('Use the format YYYY-MM-DD.'),
        _('The end date is before the start date.'),
    ]


def get_helpers():
    return {
        'theme_ejemplo_hub_data': page_data,
        'theme_ejemplo_hub_is_hub': is_hub,
        'theme_ejemplo_hub_can_manage': can_manage,
        'theme_ejemplo_hub_paragraphs': R.paragraphs,
        'theme_ejemplo_hub_report_choices': lambda: initiatives_for_user(_user()),
        'theme_ejemplo_hub_report_links': report_links,
        'theme_ejemplo_hub_initiative_chips': initiative_chips,
    }
