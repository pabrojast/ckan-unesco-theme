# =============================================================================
# Initiative hub: reglas puras del formato nuevo de página de iniciativa.
#
# Sin CKAN ni base de datos: validación de la nómina de asociados, de los
# sitios de trabajo, del registro de actividades y del bloque `hub` de
# initiative_page.details, y la agregación que alimenta el dashboard
# "Working locations and activities". Se prueba sin CKAN
# (tests/test_initiative_hub_rules.py).
#
# El resto del formato está en initiative_hub_store.py (tablas),
# initiative_hub.py (datos de página, acciones y permisos) e
# initiative_hub_views.py (rutas). Ver docs/obsidian-vault/Initiative hub.md.
# =============================================================================
import datetime
import json
import re

ROLES = (
    ('coordinator', 'Coordinator'),
    ('vice_coordinator', 'Vice-Coordinator'),
    ('national_representative', 'National representative'),
    ('member', 'Member'),
)
ROLE_CODES = tuple(code for code, _label in ROLES)
# Roles con una sola persona por iniciativa; el representante nacional es
# único por país.
SINGLE_ROLES = ('coordinator', 'vice_coordinator')

ACTIVITY_TYPES = (
    ('meeting', 'Meeting or workshop'),
    ('training', 'Training and capacity building'),
    ('monitoring', 'Monitoring and research'),
    ('other', 'Other activity'),
)
ACTIVITY_TYPE_CODES = tuple(code for code, _label in ACTIVITY_TYPES)

SITE_KINDS = (
    ('site', 'Monitored site'),
    ('venue', 'Meeting or training venue'),
)
SITE_KIND_CODES = tuple(code for code, _label in SITE_KINDS)

MAX_ASSOCIATES = 400
MAX_SITES = 400
MAX_COUNTRIES = 120
MAX_PARTNERS = 24
MAX_LINKS = 24
MAX_CARDS = 8
MAX_PARAGRAPHS = 8

SLUG = re.compile(r'^[a-z0-9][a-z0-9_-]{0,99}$')
HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
YEAR = re.compile(r'(?<!\d)(1[89]\d\d|20\d\d)(?!\d)')

DEFAULT_ACCENT = '#0066B8'


class Invalid(Exception):
    """Datos rechazados. `errors` es {campo: [mensajes]}."""

    def __init__(self, errors):
        super().__init__('; '.join('%s: %s' % (k, ', '.join(v)) for k, v in sorted(errors.items())))
        self.errors = errors


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------
def text(value, limit):
    """Texto de una línea, sin controles, recortado a `limit` caracteres."""
    if value is None:
        return ''
    if not isinstance(value, str):
        value = str(value)
    value = re.sub(r'[\x00-\x1f\x7f]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()[:limit]


def long_text(value, limit):
    """Texto con párrafos (se conservan los saltos de línea)."""
    if value is None:
        return ''
    if not isinstance(value, str):
        value = str(value)
    value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+', ' ', value).replace('\r\n', '\n').replace('\r', '\n')
    lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in value.split('\n')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()[:limit]


def paragraphs(value):
    """Lista de párrafos de un texto largo (para las plantillas)."""
    return [p.strip() for p in re.split(r'\n\s*\n', value or '') if p.strip()]


def boolean(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def integer(value, default=0, lo=0, hi=100000):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def slug(value):
    value = text(value, 100).lower()
    return value if SLUG.match(value) else ''


def safe_url(value):
    """URL http(s) o ruta local del sitio; cualquier otro esquema se descarta."""
    value = text(value, 600)
    if not value:
        return ''
    if value.startswith('/') and not value.startswith('//'):
        return value
    if re.match(r'^https?://[^\s<>"\']+$', value, re.I):
        return value
    return ''


def iso_date(value):
    value = text(value, 10)
    if not value:
        return ''
    if not ISO_DATE.match(value):
        return None
    try:
        datetime.date(int(value[:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        return None
    return value


def _float(value, lo, hi):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number < lo or number > hi:
        return None
    return round(number, 5)


def slug_list(values, limit=MAX_COUNTRIES):
    out = []
    if isinstance(values, str):
        values = re.split(r'[,\s]+', values)
    for value in values or []:
        code = slug(value)
        if code and code not in out:
            out.append(code)
    return out[:limit]


def script_json(payload):
    """JSON para incrustar en <script type="application/json">: sin los
    caracteres < > & literales, para que ningún texto pueda cerrar la etiqueta."""
    return (json.dumps(payload, ensure_ascii=False)
            .replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026'))


HUB_SEARCH_FLAG = 'ext_initiative_hub'


def hub_search_extras():
    """`extras` de las búsquedas de la portada: las marca para que el filtro
    del tema que quita los documentos en /group/<name> no las vacíe."""
    return {HUB_SEARCH_FLAG: '1'}


def is_hub_search(search_params):
    """True si la búsqueda la hizo la portada del formato nuevo (elige sus
    tipos ella misma, también documentos)."""
    extras = (search_params or {}).get('extras')
    return bool(isinstance(extras, dict) and extras.get(HUB_SEARCH_FLAG))


def initials(name):
    """Iniciales para el avatar de la nómina (se ignoran los tratamientos)."""
    words = [w for w in re.split(r'[\s.\-]+', name or '') if w]
    words = [w for w in words if w.lower() not in ('dr', 'dra', 'prof', 'ing', 'mr', 'mrs', 'ms', 'sr', 'sra')]
    # Las partículas de un apellido no cuentan: "Rafael da Rocha" es RR.
    words = [w for w in words if w.lower() not in ('da', 'de', 'del', 'di', 'do', 'dos', 'la', 'las', 'los',
                                                   'van', 'von', 'der', 'den', 'y', 'e')] or words
    if not words:
        return '?'
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


# --------------------------------------------------------------------------
# Nómina de asociados
# --------------------------------------------------------------------------
def clean_associate(data):
    errors = {}
    name = text(data.get('name'), 200)
    if not name:
        errors.setdefault('name', []).append('A name is required.')
    role = text(data.get('role'), 40) or 'member'
    if role not in ROLE_CODES:
        errors.setdefault('role', []).append('Unknown role.')
    country = slug(data.get('country'))
    if data.get('country') and not country:
        errors.setdefault('country', []).append('Unknown country.')
    if role == 'national_representative' and not country:
        errors.setdefault('country', []).append('A national representative needs a country.')
    email = text(data.get('email'), 200)
    if email and not EMAIL.match(email):
        errors.setdefault('email', []).append('Invalid email address.')
    if errors:
        raise Invalid(errors)
    return {
        'name': name, 'role': role, 'country': country,
        'organization': text(data.get('organization'), 300),
        'email': email,
        'user_id': text(data.get('user_id'), 100),
        'public': boolean(data.get('public', True)),
        'position': integer(data.get('position'), 0),
    }


def roster_conflicts(rows):
    """Errores de unicidad de una nómina completa: un coordinador, un
    vice-coordinador y un representante nacional por país."""
    errors = []
    seen = {}
    for row in rows:
        role = row.get('role')
        if role in SINGLE_ROLES:
            key = (role, '')
        elif role == 'national_representative':
            key = (role, row.get('country') or '')
        else:
            continue
        if key in seen:
            errors.append({'role': role, 'country': key[1],
                           'names': [seen[key], row.get('name') or '']})
        else:
            seen[key] = row.get('name') or ''
    return errors


def conflicts_with(candidate, existing_rows, ignore_id=None):
    """True si `candidate` ocuparía un puesto único ya ocupado por otra fila."""
    rows = [r for r in existing_rows if not ignore_id or r.get('id') != ignore_id]
    return bool(roster_conflicts(rows + [candidate]))


def sort_associates(rows):
    order = {code: i for i, code in enumerate(ROLE_CODES)}
    return sorted(rows, key=lambda r: (order.get(r.get('role'), 99), r.get('position') or 0,
                                       (r.get('country') or ''), (r.get('name') or '').lower()))


# --------------------------------------------------------------------------
# Sitios de trabajo y sedes
# --------------------------------------------------------------------------
def clean_site(data):
    errors = {}
    name = text(data.get('name'), 200)
    if not name:
        errors.setdefault('name', []).append('A name is required.')
    kind = text(data.get('kind'), 20) or 'site'
    if kind not in SITE_KIND_CODES:
        errors.setdefault('kind', []).append('Unknown kind of site.')
    lat = _float(data.get('lat'), -90, 90)
    lon = _float(data.get('lon'), -180, 180)
    if lat is None:
        errors.setdefault('lat', []).append('Latitude must be between -90 and 90.')
    if lon is None:
        errors.setdefault('lon', []).append('Longitude must be between -180 and 180.')
    country = slug(data.get('country'))
    if data.get('country') and not country:
        errors.setdefault('country', []).append('Unknown country.')
    url = safe_url(data.get('url'))
    if data.get('url') and not url:
        errors.setdefault('url', []).append('Links must start with http://, https:// or /.')
    if errors:
        raise Invalid(errors)
    return {
        'kind': kind, 'name': name, 'label': text(data.get('label'), 60) or name[:60],
        'country': country, 'lat': lat, 'lon': lon,
        'note': text(data.get('note'), 600), 'url': url,
        'position': integer(data.get('position'), 0),
    }


# --------------------------------------------------------------------------
# Registro de actividades
# --------------------------------------------------------------------------
def clean_activity(data):
    """Registro propio de la iniciativa (no es una actividad IHP-IX)."""
    errors = {}
    title = text(data.get('title'), 300)
    if not title:
        errors.setdefault('title', []).append('A title is required.')
    kind = text(data.get('activity_type'), 20) or 'other'
    if kind not in ACTIVITY_TYPE_CODES:
        errors.setdefault('activity_type', []).append('Unknown type of activity.')
    start = iso_date(data.get('start_date'))
    end = iso_date(data.get('end_date'))
    if start is None:
        errors.setdefault('start_date', []).append('Use the format YYYY-MM-DD.')
    if end is None:
        errors.setdefault('end_date', []).append('Use the format YYYY-MM-DD.')
    if start and end and end < start:
        errors.setdefault('end_date', []).append('The end date is before the start date.')
    url = safe_url(data.get('url'))
    if data.get('url') and not url:
        errors.setdefault('url', []).append('Links must start with http://, https:// or /.')
    if errors:
        raise Invalid(errors)
    return {
        'title': title, 'activity_type': kind,
        'when_text': text(data.get('when_text'), 80),
        'start_date': start or '', 'end_date': end or '',
        'where_text': text(data.get('where_text'), 200),
        'countries': slug_list(data.get('countries')),
        'summary': long_text(data.get('summary'), 1500),
        'url': url, 'source': text(data.get('source'), 120),
        'public': boolean(data.get('public', True)),
    }


def activity_year(activity):
    """Año de una actividad: el de su fecha de inicio o el primero que
    aparezca en el texto libre ("Since 1991", "May 2007")."""
    start = activity.get('start_date') or ''
    if len(start) >= 4 and start[:4].isdigit():
        return int(start[:4])
    match = YEAR.search(activity.get('when_text') or '')
    return int(match.group(1)) if match else None


def ihpix_type(activity):
    """Tipo del dashboard para una actividad IHP-IX, a partir de sus campos
    de tipo. El admin de la iniciativa puede corregirlo en el enlace."""
    knowledge = (activity.get('knowledge_activity_type') or '').lower()
    if 'training' in knowledge or (activity.get('training_type') or '').strip():
        return 'training'
    if any(word in knowledge for word in ('seminar', 'webinar', 'conference', 'roundtable', 'workshop', 'meeting')):
        return 'meeting'
    if (activity.get('scientific_product_type') or '').strip() or (activity.get('knowledge_product_type') or '').strip():
        return 'monitoring'
    return 'other'


def _period(start, end):
    months = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
              'August', 'September', 'October', 'November', 'December')

    def fmt(value):
        return '%s %s' % (months[int(value[5:7]) - 1], value[:4])
    if start and end and start[:7] != end[:7]:
        return '%s – %s' % (fmt(start), fmt(end))
    if start:
        return fmt(start)
    if end:
        return fmt(end)
    return ''


def display_activity(row, ihpix=None, ihpix_url=''):
    """Actividad tal como se muestra: un registro propio, o un puntero
    resuelto contra su actividad IHP-IX (`ihpix`, dict). Devuelve None si el
    puntero no tiene actividad publicada o no es público."""
    if not row.get('public'):
        return None
    if row.get('ihpix_activity_id'):
        if not ihpix or ihpix.get('status') != 'published':
            return None
        start = str(ihpix.get('start_date') or '')[:10]
        end = str(ihpix.get('end_date') or '')[:10]
        countries = slug_list([ihpix.get('country')] + list(ihpix.get('member_states') or []))
        kind = row.get('activity_type') or ihpix_type(ihpix)
        if kind not in ACTIVITY_TYPE_CODES:
            kind = 'other'
        out = {
            'id': row.get('id'), 'origin': 'ihpix', 'activity_type': kind,
            'title': text(ihpix.get('title'), 300),
            'when_text': _period(start, end), 'start_date': start, 'end_date': end,
            'where_text': text(ihpix.get('institution'), 200),
            'countries': countries,
            'summary': long_text(ihpix.get('description'), 600),
            'url': ihpix_url, 'source': 'IHP-IX',
        }
    else:
        kind = row.get('activity_type') or 'other'
        out = {
            'id': row.get('id'), 'origin': 'own',
            'activity_type': kind if kind in ACTIVITY_TYPE_CODES else 'other',
            'title': row.get('title') or '',
            'when_text': row.get('when_text') or _period(row.get('start_date') or '', row.get('end_date') or ''),
            'start_date': row.get('start_date') or '', 'end_date': row.get('end_date') or '',
            'where_text': row.get('where_text') or '',
            'countries': list(row.get('countries') or []),
            'summary': row.get('summary') or '',
            'url': row.get('url') or '', 'source': row.get('source') or '',
        }
    out['year'] = activity_year(out)
    return out


def sort_activities(activities):
    """Más recientes primero; las que no tienen año, al final."""
    return sorted(activities, key=lambda a: (a.get('year') or 0, a.get('start_date') or ''), reverse=True)


# --------------------------------------------------------------------------
# Bloque `hub` de initiative_page.details
# --------------------------------------------------------------------------
def _cards(values, fields, limit=MAX_CARDS):
    out = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        card = {}
        for name, kind, size in fields:
            raw = item.get(name)
            if kind == 'url':
                card[name] = safe_url(raw)
            elif kind == 'long':
                card[name] = long_text(raw, size)
            elif kind == 'bool':
                card[name] = boolean(raw)
            else:
                card[name] = text(raw, size)
        if card.get(fields[0][0]):
            out.append(card)
    return out[:limit]


def _links(values, limit=MAX_LINKS):
    out = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        url = safe_url(item.get('url'))
        label = text(item.get('label'), 160)
        if url and label:
            out.append({'label': label, 'url': url})
    return out[:limit]


def empty_hub():
    return clean_hub({})


def clean_hub(data):
    """Normaliza el bloque `hub`: nunca falla, descarta lo que no entiende."""
    data = data if isinstance(data, dict) else {}
    accent = text(data.get('accent'), 7)
    countries = []
    seen = set()
    for item in data.get('countries') or []:
        if isinstance(item, str):
            item = {'slug': item}
        if not isinstance(item, dict):
            continue
        code = slug(item.get('slug'))
        if not code or code in seen:
            continue
        seen.add(code)
        lat = _float(item.get('lat'), -90, 90) if item.get('lat') not in (None, '') else None
        lon = _float(item.get('lon'), -180, 180) if item.get('lon') not in (None, '') else None
        countries.append({
            'slug': code, 'note': long_text(item.get('note'), 800),
            'link_label': text(item.get('link_label'), 160),
            'link_url': safe_url(item.get('link_url')),
            # Centro del país para el mapa (opcional): si falta se usa el de
            # IHP-IX y, en su defecto, el centro de sus sitios.
            'lat': lat if lon is not None else None,
            'lon': lon if lat is not None else None,
        })
    partners = []
    for item in data.get('partners') or []:
        if not isinstance(item, dict):
            continue
        name = text(item.get('name'), 200)
        if not name:
            continue
        partners.append({
            'name': name, 'eyebrow': text(item.get('eyebrow'), 120),
            'text': long_text(item.get('text'), 3000),
            'url': safe_url(item.get('url')), 'url_label': text(item.get('url_label'), 120),
            'logo': safe_url(item.get('logo')),
            'image': safe_url(item.get('image')), 'image_alt': text(item.get('image_alt'), 200),
            'image_credit': text(item.get('image_credit'), 200),
            'featured': boolean(item.get('featured')),
            'links': _links(item.get('links'), 8),
        })
    intros = {}
    for key in ('about_link', 'dashboard', 'datasets', 'stories', 'events', 'news', 'publications',
                'learning', 'members', 'contribute', 'activities', 'partners', 'footer_note'):
        intros[key] = long_text((data.get('intros') or {}).get(key), 600)
    images = {}
    for key in ('activities_hero', 'activities_cta'):
        img = (data.get('images') or {}).get(key) or {}
        images[key] = {'url': safe_url(img.get('url')), 'alt': text(img.get('alt'), 200),
                       'credit': text(img.get('credit'), 200)}
    return {
        'enabled': boolean(data.get('enabled')),
        'accent': accent if HEX.match(accent) else DEFAULT_ACCENT,
        'region': text(data.get('region'), 160),
        'countries': countries[:MAX_COUNTRIES],
        'story_ideas': _cards(data.get('story_ideas'), (
            ('title', 'text', 200), ('text', 'long', 600), ('image', 'url', 0),
            ('alt', 'text', 200), ('credit', 'text', 200))),
        'dataset_suggestions': _cards(data.get('dataset_suggestions'), (
            ('title', 'text', 160), ('text', 'text', 300))),
        'dataset_note': long_text(data.get('dataset_note'), 600),
        'learning_highlights': _cards(data.get('learning_highlights'), (
            ('title', 'text', 200), ('text', 'long', 600), ('meta', 'text', 160),
            ('image', 'url', 0), ('alt', 'text', 200), ('credit', 'text', 200), ('url', 'url', 0))),
        'partners': partners[:MAX_PARTNERS],
        'links': _links(data.get('links')),
        'intros': intros,
        'images': images,
    }


# --------------------------------------------------------------------------
# Dashboard "Working locations and activities"
# --------------------------------------------------------------------------
def build_dashboard(countries, associates, sites, activities):
    """Agrega nómina, sitios y actividades por país.

    countries   [{'slug', 'title', 'lat', 'lon', 'image', 'note', 'link_label', 'link_url'}]
    associates  filas públicas de la nómina
    sites       filas de initiative_site
    activities  salida de display_activity (solo las visibles)

    Devuelve un dict serializable a JSON: kpis, countries, types, years,
    activities y sites. El país de un sitio o actividad que no esté en la
    lista de la iniciativa no genera tarjeta de país, pero sí cuenta en los
    totales.
    """
    by_slug = {}
    ordered = []
    for country in countries:
        entry = {
            'slug': country['slug'], 'title': country.get('title') or country['slug'],
            'lat': country.get('lat'), 'lon': country.get('lon'),
            'image': country.get('image') or '', 'url': country.get('url') or '',
            'note': country.get('note') or '',
            'link_label': country.get('link_label') or '', 'link_url': country.get('link_url') or '',
            'representative': None, 'sites': [], 'activities': [], 'count': 0,
        }
        by_slug[entry['slug']] = entry
        ordered.append(entry)

    representatives = 0
    for person in associates:
        if person.get('role') != 'national_representative':
            continue
        representatives += 1
        entry = by_slug.get(person.get('country') or '')
        if entry and not entry['representative']:
            entry['representative'] = {'name': person.get('name') or '',
                                       'organization': person.get('organization') or ''}

    site_rows = []
    for index, site in enumerate(sites):
        row = {'id': site.get('id'), 'kind': site.get('kind') or 'site', 'name': site.get('name') or '',
               'label': site.get('label') or site.get('name') or '', 'country': site.get('country') or '',
               'lat': site.get('lat'), 'lon': site.get('lon'), 'note': site.get('note') or '',
               'url': site.get('url') or ''}
        site_rows.append(row)
        entry = by_slug.get(row['country'])
        if entry:
            entry['sites'].append(index)

    type_counts = {code: 0 for code in ACTIVITY_TYPE_CODES}
    year_counts = {}
    activity_rows = []
    for index, activity in enumerate(activities):
        activity_rows.append(activity)
        kind = activity.get('activity_type') or 'other'
        type_counts[kind] = type_counts.get(kind, 0) + 1
        year = activity.get('year')
        if year:
            year_counts[year] = year_counts.get(year, 0) + 1
        for code in activity.get('countries') or []:
            entry = by_slug.get(code)
            if entry:
                entry['activities'].append(index)
                entry['count'] += 1

    # Un país sin coordenadas propias usa el centro de sus sitios.
    for entry in ordered:
        if entry['lat'] is None or entry['lon'] is None:
            points = [(site_rows[i]['lat'], site_rows[i]['lon']) for i in entry['sites']
                      if site_rows[i]['lat'] is not None and site_rows[i]['lon'] is not None]
            if points:
                entry['lat'] = round(sum(p[0] for p in points) / len(points), 4)
                entry['lon'] = round(sum(p[1] for p in points) / len(points), 4)

    return {
        'kpis': {
            'activities': len(activity_rows),
            'countries': len(ordered),
            'sites': len([s for s in site_rows if s['kind'] == 'site']),
            'venues': len([s for s in site_rows if s['kind'] == 'venue']),
            'representatives': representatives,
        },
        'countries': ordered,
        'types': [{'code': code, 'count': type_counts.get(code, 0)} for code in ACTIVITY_TYPE_CODES
                  if type_counts.get(code, 0)],
        'years': [{'year': year, 'count': year_counts[year]} for year in sorted(year_counts)],
        'activities': activity_rows,
        'sites': site_rows,
    }


def filter_activities(activities, activity_type='', country=''):
    """Filtro de la pestaña Activities (el mismo que aplica el JS)."""
    out = []
    for activity in activities:
        if activity_type and activity.get('activity_type') != activity_type:
            continue
        if country and country not in (activity.get('countries') or []):
            continue
        out.append(activity)
    return out
