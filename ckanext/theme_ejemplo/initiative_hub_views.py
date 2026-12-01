# =============================================================================
# Initiative hub: rutas del formato nuevo de página de iniciativa.
#
#   /group/<name>/activities          pestaña Activities (pública)
#   /group/<name>/partners            pestaña Partners (pública)
#   /group/<name>/manage[/<section>]  panel de los admin de la iniciativa
#
# La portada sigue en /group/<name> (group.read): la pinta
# templates/group/read.html con la configuración de initiative_hub.landing_conf.
# =============================================================================
import ckan.model as model
import ckan.plugins.toolkit as tk
from ckan.common import current_user
from flask import current_app, request
from flask_wtf.csrf import validate_csrf
from wtforms.validators import ValidationError as CSRFValidationError

from ckanext.theme_ejemplo import initiative
from ckanext.theme_ejemplo import initiative_hub as hub
from ckanext.theme_ejemplo import initiative_hub_rules as R
from ckanext.theme_ejemplo import initiative_hub_store as S

_ = tk._

SECTIONS = ('overview', 'associates', 'countries', 'activities', 'partners', 'content')
INTRO_KEYS = ('dashboard', 'datasets', 'stories', 'events', 'news', 'publications', 'learning',
              'members', 'contribute', 'activities', 'partners', 'footer_note')


def _validate_post():
    # El blueprint del tema puede estar exento de CSRF; estas rutas no.
    field = current_app.config.get('WTF_CSRF_FIELD_NAME', 'csrf_token')
    try:
        validate_csrf(request.form.get(field))
    except CSRFValidationError:
        tk.abort(400, _('Invalid security token. Reload the page and try again.'))


# --------------------------------------------------------------------------
# Páginas públicas
# --------------------------------------------------------------------------
def _hub_group(name):
    group = hub.group_or_404(name)
    if not group or not hub.is_hub(group):
        tk.abort(404, _('Page not found'))
    return group


def activities(name):
    group = _hub_group(name)
    return tk.render('initiative/hub/tab.html', extra_vars={
        'group_dict': group, 'group_type': 'group', 'hub_tab': 'activities'})


def partners(name):
    group = _hub_group(name)
    return tk.render('initiative/hub/tab.html', extra_vars={
        'group_dict': group, 'group_type': 'group', 'hub_tab': 'partners'})


# --------------------------------------------------------------------------
# Panel de administración
# --------------------------------------------------------------------------
def _upload(field):
    """URL local de una imagen subida en `field`, o '' si no se envió."""
    upload = request.files.get(field)
    if upload is None or not getattr(upload, 'filename', ''):
        return ''
    return initiative.store_image(upload)


def _image(prefix, index, name):
    """Imagen de una fila repetible: la subida, o la URL que ya tenía."""
    return _upload('%s-%d-%s_file' % (prefix, index, name)) or request.form.get('%s-%d-%s' % (prefix, index, name)) or ''


def _lines_to_links(value):
    links = []
    for line in (value or '').splitlines():
        if '|' not in line:
            continue
        label, url = line.split('|', 1)
        links.append({'label': label.strip(), 'url': url.strip()})
    return links


def _errors(error):
    messages = []
    for key, values in (getattr(error, 'error_dict', None) or {}).items():
        if isinstance(values, (list, tuple)):
            values = ', '.join(str(v) for v in values)
        messages.append('%s: %s' % (key, values))
    return '; '.join(messages) or str(error)


def _post_overview(group):
    hub.save_hub(group, {
        'enabled': bool(request.form.get('enabled')),
        'accent': request.form.get('accent') or R.DEFAULT_ACCENT,
        'region': request.form.get('region') or '',
    })
    return _('The page format was saved.')


def _post_associates(group, op):
    if op == 'delete':
        hub.delete_row(group, 'associate', request.form.get('id') or '')
        return _('The associate was removed.')
    data = {key: request.form.get(key) or '' for key in
            ('name', 'role', 'country', 'organization', 'email', 'position')}
    data['public'] = bool(request.form.get('public'))
    username = (request.form.get('user') or '').strip()
    if username:
        user = model.User.get(username)
        if not user or user.state != 'active':
            raise tk.ValidationError({'user': [_('That account does not exist.')]})
        data['user_id'] = user.id
    hub.save_associate(group, data, row_id=request.form.get('id') or None)
    return _('The associate was saved.')


def _post_countries(group, op):
    if op == 'site_delete':
        hub.delete_row(group, 'site', request.form.get('id') or '')
        return _('The site was removed.')
    if op == 'site_save':
        data = {key: request.form.get(key) or '' for key in
                ('kind', 'name', 'label', 'country', 'lat', 'lon', 'note', 'url', 'position')}
        hub.save_site(group, data, row_id=request.form.get('id') or None)
        return _('The site was saved.')
    rows = initiative._rows(request.form, 'country', ('slug', 'note', 'link_label', 'link_url', 'lat', 'lon'))
    hub.save_hub(group, {'countries': [row for row in rows if row.get('slug')]})
    return _('The countries were saved.')


def _post_activities(group, op):
    row_id = request.form.get('id') or ''
    if op == 'delete':
        hub.delete_row(group, 'activity', row_id)
        return _('The activity was removed from this initiative.')
    if op == 'attach':
        hub.attach_ihpix(group, request.form.get('activity_id') or '', public=bool(request.form.get('public', '1')))
        return _('The IHP-IX activity was added.')
    if op == 'flags':
        hub.set_activity_flags(group, row_id, public=bool(request.form.get('public')),
                               activity_type=request.form.get('activity_type') or '')
        return _('The activity was updated.')
    data = {key: request.form.get(key) or '' for key in
            ('title', 'activity_type', 'when_text', 'start_date', 'end_date', 'where_text', 'summary', 'url', 'source')}
    data['countries'] = request.form.getlist('countries')
    data['public'] = bool(request.form.get('public'))
    hub.save_activity(group, data, row_id=row_id or None)
    return _('The activity was saved.')


def _post_partners(group, op):
    if op == 'links':
        rows = initiative._rows(request.form, 'link', ('label', 'url'))
        hub.save_hub(group, {'links': rows})
        return _('The links were saved.')
    partners_rows = []
    fields = ('name', 'eyebrow', 'text', 'url', 'url_label', 'logo', 'image', 'image_alt', 'image_credit',
              'featured', 'links')
    for index, row in initiative._rows(request.form, 'partner', fields, with_index=True):
        if not row.get('name'):
            continue
        row['logo'] = _image('partner', index, 'logo')
        row['image'] = _image('partner', index, 'image')
        row['featured'] = bool(row.get('featured'))
        row['links'] = _lines_to_links(row.get('links'))
        partners_rows.append(row)
    hub.save_hub(group, {'partners': partners_rows})
    return _('The partners were saved.')


def _post_content(group):
    stories = []
    for index, row in initiative._rows(request.form, 'story', ('title', 'text', 'image', 'alt', 'credit'),
                                       with_index=True):
        if row.get('title'):
            row['image'] = _image('story', index, 'image')
            stories.append(row)
    learning = []
    for index, row in initiative._rows(request.form, 'learn',
                                       ('title', 'text', 'meta', 'image', 'alt', 'credit', 'url'), with_index=True):
        if row.get('title'):
            row['image'] = _image('learn', index, 'image')
            learning.append(row)
    images = {}
    for key in ('activities_hero', 'activities_cta'):
        images[key] = {
            'url': _upload('image-%s_file' % key) or request.form.get('image-%s' % key) or '',
            'alt': request.form.get('image-%s-alt' % key) or '',
            'credit': request.form.get('image-%s-credit' % key) or '',
        }
    hub.save_hub(group, {
        'story_ideas': stories,
        'dataset_suggestions': initiative._rows(request.form, 'suggest', ('title', 'text')),
        'dataset_note': request.form.get('dataset_note') or '',
        'learning_highlights': learning,
        'intros': {key: request.form.get('intro-%s' % key) or '' for key in INTRO_KEYS},
        'images': images,
    })
    return _('The page content was saved.')


def manage(name, section='overview'):
    if section not in SECTIONS:
        tk.abort(404, _('Page not found'))
    if not current_user.is_authenticated:
        return tk.redirect_to('user.login', came_from=request.path)
    group = hub.group_or_404(name)
    if not group:
        tk.abort(404, _('Initiative not found'))
    if not hub.can_manage(group):
        tk.abort(403, _('Only the initiative administrators can change this.'))
    hub.init_db()

    if request.method == 'POST':
        _validate_post()
        op = request.form.get('op') or ''
        try:
            if section == 'overview':
                message = _post_overview(group)
            elif section == 'associates':
                message = _post_associates(group, op)
            elif section == 'countries':
                message = _post_countries(group, op)
            elif section == 'activities':
                message = _post_activities(group, op)
            elif section == 'partners':
                message = _post_partners(group, op)
            else:
                message = _post_content(group)
        except tk.ValidationError as error:
            model.Session.rollback()
            tk.h.flash_error(_errors(error))
        except (tk.ObjectNotFound, tk.NotAuthorized) as error:
            model.Session.rollback()
            tk.h.flash_error(str(error))
        else:
            tk.h.flash_success(message)
        return tk.redirect_to('theme_ejemplo.initiative_hub_manage_section', name=name, section=section)

    page = initiative.get_page_by_group(group['id'])
    hub_block = hub.hub_of(page)
    catalog = hub.country_catalog()
    gid = group['id']
    extra = {
        'group_dict': group, 'group_type': 'group', 'section': section, 'sections': SECTIONS,
        'hub': hub_block, 'has_page': bool(page),
        'country_choices': hub.country_choices(),
        'country_titles': {slug: info['title'] for slug, info in catalog.items()},
        'roles': R.ROLES, 'activity_types': R.ACTIVITY_TYPES, 'site_kinds': R.SITE_KINDS,
        'intro_keys': INTRO_KEYS,
        'join': hub._join_state(group),
    }
    if section == 'associates':
        people = R.sort_associates(S.rows('associate', gid))
        usernames = {}
        for person in people:
            if person['user_id']:
                user = model.User.get(person['user_id'])
                usernames[person['id']] = user.name if user else ''
        extra.update(associates=people, usernames=usernames)
    elif section == 'countries':
        extra.update(sites=S.rows('site', gid))
    elif section == 'activities':
        query = request.args.get('q') or ''
        extra.update(activities=hub.managed_activities(gid), q=query,
                     results=hub.search_ihpix(query, gid) if query else [])
    elif section == 'overview':
        extra.update(counts={
            'associates': len(S.rows('associate', gid)), 'sites': len(S.rows('site', gid)),
            'activities': len(S.rows('activity', gid)), 'countries': len(hub_block['countries']),
            'partners': len(hub_block['partners']),
        })
    return tk.render('initiative/hub/manage/%s.html' % section, extra_vars=extra)


def register(blueprint):
    blueprint.add_url_rule('/group/<name>/activities', 'initiative_hub_activities', activities, methods=['GET'])
    blueprint.add_url_rule('/group/<name>/partners', 'initiative_hub_partners', partners, methods=['GET'])
    blueprint.add_url_rule('/group/<name>/manage', 'initiative_hub_manage', manage, methods=['GET', 'POST'])
    blueprint.add_url_rule('/group/<name>/manage/<section>', 'initiative_hub_manage_section', manage,
                           methods=['GET', 'POST'])
