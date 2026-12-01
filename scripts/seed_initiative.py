#!/usr/bin/env python3
"""Carga repetible del contenido de una iniciativa con el formato nuevo.

Lee un archivo de datos (por defecto ckanext/theme_ejemplo/data/initiatives/gtnh.json)
y deja en un portal CKAN, por su API:

  1. el grupo de la iniciativa (lo crea si falta);
  2. las imágenes de la página, subidas desde una carpeta local (opcional);
  3. textos, países, nómina, sitios y actividades propias (initiative_hub_import);
  4. las reuniones como páginas water-events, enlazadas a la iniciativa y al país;
  5. las publicaciones como datasets `documents` en el grupo.

Cada paso busca antes lo que ya existe (por nombre o clave estable), así que
repetir la carga actualiza y no duplica. Con --dry-run solo lee.

Uso (DEV, con un token temporal de la cuenta de servicio, nunca una personal):

  python3 scripts/seed_initiative.py --url https://data.dev-wins.com \\
      --token-file /ruta/token.txt --owner-org <organización> \\
      --contact-email <correo> --images /ruta/a/assets

No se ejecuta dentro del pod: el CLI de CKAN carga toda la aplicación.
"""
import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

LANGUAGES = {
    'en': 'http://publications.europa.eu/resource/authority/language/ENG',
    'es': 'http://publications.europa.eu/resource/authority/language/SPA',
    'fr': 'http://publications.europa.eu/resource/authority/language/FRA',
}
STEPS = ('group', 'images', 'hub', 'events', 'publications')
NAMESPACE = uuid.UUID('6f0c1b52-7d3e-4f6a-9d52-1c0a3b9e2a11')


class Api:
    def __init__(self, url, token, dry_run=False):
        self.base = url.rstrip('/') + '/api/3/action/'
        self.token = token
        self.dry_run = dry_run

    def call(self, action, data=None, write=False):
        if write and self.dry_run:
            print('   [dry-run] %s' % action)
            return {}
        body = json.dumps(data or {}).encode('utf-8')
        request = urllib.request.Request(self.base + action, data=body, headers={
            'Content-Type': 'application/json', 'Authorization': self.token,
            'User-Agent': 'initiative-seed/1.0'})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    payload = json.load(response)
                break
            except urllib.error.HTTPError as error:
                detail = error.read().decode('utf-8', 'replace')
                # El portal o su buscador pueden no responder un momento; la
                # carga es repetible, así que se reintenta sin riesgo.
                if error.code in (502, 503, 504) and attempt < 3:
                    time.sleep(15 * (attempt + 1))
                    continue
                try:
                    detail = json.dumps(json.loads(detail).get('error'), ensure_ascii=False)
                except ValueError:
                    detail = detail[:400]
                raise ApiError(error.code, action, detail)
        if not payload.get('success'):
            raise ApiError(200, action, json.dumps(payload.get('error'), ensure_ascii=False))
        return payload['result']

    def get(self, action, data):
        """Lectura que devuelve None si el objeto no existe."""
        try:
            return self.call(action, data)
        except ApiError as error:
            if error.status in (403, 404):
                return None
            raise


class ApiError(Exception):
    def __init__(self, status, action, detail):
        super().__init__('%s → HTTP %s: %s' % (action, status, detail))
        self.status = status


def step_group(api, data):
    group = data['group']
    current = api.get('group_show', {'id': group['name'], 'include_datasets': False})
    if not current:
        api.call('group_create', {'name': group['name'], 'title': group['title'],
                                  'description': group['description'], 'type': 'group'}, write=True)
        return 'created'
    if current.get('title') != group['title'] or (current.get('description') or '') != group['description']:
        api.call('group_patch', {'id': current['id'], 'title': group['title'],
                                 'description': group['description']}, write=True)
        return 'updated'
    return 'unchanged'


def _as_jpeg(path):
    """(nombre, bytes). CKAN admite PNG, GIF y JPEG para las imágenes de grupo:
    los .webp del diseño se convierten a JPEG con Pillow."""
    name = os.path.basename(path)
    with open(path, 'rb') as handle:
        raw = handle.read()
    if not name.lower().endswith('.webp'):
        return name, raw
    try:
        from PIL import Image
    except ImportError:
        raise SystemExit('Pillow is needed to convert %s to JPEG (pip install pillow).' % name)
    image = Image.open(io.BytesIO(raw)).convert('RGB')
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=86, optimize=True)
    return name[:-5] + '.jpg', out.getvalue()


def step_images(api, data, folder):
    """Sube las imágenes y devuelve {marcador: url}."""
    urls = {}
    for logical, filename in data.get('image_files', {}).items():
        path = os.path.join(folder, filename)
        if not os.path.exists(path):
            path = os.path.join(folder, logical)
        if not os.path.exists(path):
            raise SystemExit('Image not found in %s: %s (or %s)' % (folder, filename, logical))
        name, raw = _as_jpeg(path)
        target = logical.rsplit('.', 1)[0] + '.' + name.rsplit('.', 1)[1]
        result = api.call('initiative_hub_upload', {
            'filename': target, 'content': base64.b64encode(raw).decode('ascii'),
            'content_type': 'image/jpeg' if target.endswith('.jpg') else 'application/octet-stream'}, write=True)
        urls['upload:' + logical] = result.get('url', '')
        print('   %s → %s (%d KB)' % (logical, result.get('url', '[dry-run]'), len(raw) // 1024))
    return urls


def _replace(value, urls):
    if isinstance(value, dict):
        return {key: _replace(item, urls) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace(item, urls) for item in value]
    if isinstance(value, str) and value in urls and urls[value]:
        return urls[value]
    return value


def step_hub(api, data, urls):
    payload = {
        'group': data['group']['name'],
        'details': _replace(data.get('details') or {}, urls),
        'hub': _replace(data.get('hub') or {}, urls),
        'associates': data.get('associates') or [],
        'sites': data.get('sites') or [],
        'activities': data.get('activities') or [],
        'prune': True,
    }
    return api.call('initiative_hub_import', payload, write=True)


def step_events(api, data):
    group = data['group']['name']
    summary = {}
    for event in data.get('events') or []:
        current = api.get('ckanext_pages_show', {'page': event['name']})
        payload = {
            'page': event['name'], 'name': event['name'], 'title': event['title'],
            'page_type': 'water-events', 'content': event['excerpt'], 'excerpt': event['excerpt'],
            'subtitle': event['subtitle'], 'location': event['location'],
            'publish_date': event['start'], 'event_end_date': event.get('end') or '',
            'initiative_groups': json.dumps([{'name': group}]),
            'country_groups': json.dumps([{'name': event['country']}]),
            'submission_action': 'publish', 'private': False,
        }
        api.call('ckanext_pages_update', payload, write=True)
        outcome = 'updated' if current else 'created'
        summary[outcome] = summary.get(outcome, 0) + 1
    return summary


def _publication_payload(publication, group, owner_org, contact_email, contact_name):
    name = '%s-%s' % (group, publication['key'])
    notes = 'Reference listed on the original site of the Working Group on Snow and Ice (GTNH).'
    if publication.get('venue'):
        notes += ' ' + publication['venue'] + '.'
    if publication.get('note'):
        notes += ' ' + publication['note']
    journal = any(word in (publication.get('venue') or '') for word in (
        'Journal', 'Annals', 'Letters', 'Research', 'Change', 'Climatology', 'Physics', 'Geomorphologie',
        'Geofísica', 'Sciences'))
    payload = {
        'type': 'documents', 'name': name[:100], 'owner_org': owner_org,
        'title': publication['title'],
        'title_translated': {'en': publication['title']},
        'notes': notes, 'notes_translated': {'en': notes},
        'document_type': 'scientific_paper' if journal else 'technical_report',
        'publication_year': str(publication['year']),
        'publisher_name': publication.get('venue') or '',
        'authors_json': [{'name': author} for author in publication['authors']],
        'dataset_scope': 'non_spatial_dataset', 'access_level': 'public',
        'language': LANGUAGES[publication.get('language') or 'en'],
        'license_id': 'notspecified',
        'identifier': str(uuid.uuid5(NAMESPACE, name)),
        'contact_email': contact_email, 'contact_name': contact_name,
        'tag_string': 'GTNH,glaciology',
        'groups': [{'name': group}] + [{'name': country} for country in publication['countries']],
    }
    if publication.get('link'):
        # Sin paréntesis tras "file": el WAF de DEV (CRS) lee "file (" como una
        # llamada a función PHP y rechaza la petición con 403.
        payload['resources'] = [{'url': publication['link'], 'name': 'Original PDF', 'format': 'PDF'}]
    return payload


def step_publications(api, data, owner_org, contact_email, contact_name):
    group = data['group']['name']
    summary = {}
    for publication in data.get('publications') or []:
        payload = _publication_payload(publication, group, owner_org, contact_email, contact_name)
        try:
            current = api.get('package_show', {'id': payload['name']})
            if current:
                payload['id'] = current['id']
                if payload.get('resources') and current.get('resources'):
                    payload['resources'][0]['id'] = current['resources'][0]['id']
                api.call('package_update', payload, write=True)
                outcome = 'updated'
            else:
                api.call('package_create', payload, write=True)
                outcome = 'created'
        except ApiError as error:
            # Decir cuál: un 403 sin cuerpo suele ser el cortafuegos de la
            # pasarela, que rechaza algunos textos corrientes.
            raise ApiError(error.status, 'publication %s' % publication['key'], str(error))
        summary[outcome] = summary.get(outcome, 0) + 1
    return summary


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--url', required=True, help='Portal, e.g. https://data.dev-wins.com')
    parser.add_argument('--token-file', help='File with an API token (or set CKAN_API_TOKEN)')
    parser.add_argument('--data', default=os.path.join(here, '..', 'ckanext', 'theme_ejemplo', 'data',
                                                       'initiatives', 'gtnh.json'))
    parser.add_argument('--images', help='Folder with the page images; without it the images already on '
                                         'the portal are kept')
    parser.add_argument('--owner-org', help='Organisation that owns the publication records')
    parser.add_argument('--contact-email', help='Contact email stored on the publication records')
    parser.add_argument('--contact-name', default='IHP-WINS')
    parser.add_argument('--only', help='Comma-separated steps: ' + ', '.join(STEPS))
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    token = os.environ.get('CKAN_API_TOKEN', '')
    if args.token_file:
        with open(args.token_file, encoding='utf-8') as handle:
            token = handle.read().strip()
    if not token:
        raise SystemExit('An API token is required (--token-file or CKAN_API_TOKEN).')
    with open(args.data, encoding='utf-8') as handle:
        data = json.load(handle)
    steps = [s.strip() for s in args.only.split(',')] if args.only else list(STEPS)
    unknown = [s for s in steps if s not in STEPS]
    if unknown:
        raise SystemExit('Unknown step(s): %s' % ', '.join(unknown))
    if 'publications' in steps and not (args.owner_org and args.contact_email):
        raise SystemExit('--owner-org and --contact-email are required for the publications step.')

    api = Api(args.url, token, args.dry_run)
    urls = {}
    try:
        if 'group' in steps:
            print('group:', step_group(api, data))
        if 'images' in steps and args.images:
            print('images:')
            urls = step_images(api, data, args.images)
        if 'hub' in steps:
            print('hub:', json.dumps(step_hub(api, data, urls), ensure_ascii=False))
        if 'events' in steps:
            print('events:', step_events(api, data))
        if 'publications' in steps:
            print('publications:', step_publications(api, data, args.owner_org, args.contact_email,
                                                     args.contact_name))
    except ApiError as error:
        print('ERROR', error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
