# -*- coding: utf-8 -*-
"""El archivo de carga de GTNH (data/initiatives/gtnh.json) pasa las mismas
reglas que el panel de administración y contiene todo lo migrado."""
import json
import re
from pathlib import Path

from ckanext.theme_ejemplo import initiative_hub_rules as R

DATA = json.loads((Path(__file__).parents[1] / 'data/initiatives/gtnh.json').read_text(encoding='utf-8'))
COUNTRIES = [c['slug'] for c in DATA['hub']['countries']]


def test_counts_of_the_migrated_content():
    assert len(DATA['publications']) == 32
    assert len(DATA['events']) == 6
    assert len(DATA['activities']) == 10
    assert len(COUNTRIES) == 9
    assert len([s for s in DATA['sites'] if s['kind'] == 'site']) == 12
    assert len([s for s in DATA['sites'] if s['kind'] == 'venue']) == 6
    assert len(DATA['associates']) == 6
    assert all(a['role'] == 'national_representative' for a in DATA['associates'])


def test_every_row_has_a_unique_key_and_is_valid():
    for plural, cleaner in (('associates', R.clean_associate), ('sites', R.clean_site),
                            ('activities', R.clean_activity)):
        keys = [row['key'] for row in DATA[plural]]
        assert len(keys) == len(set(keys)), plural
        for row in DATA[plural]:
            cleaner(row)
    assert R.roster_conflicts([R.clean_associate(row) for row in DATA['associates']]) == []


def test_rows_only_use_countries_of_the_initiative():
    used = {row['country'] for row in DATA['associates'] + DATA['sites'] if row['country']}
    for activity in DATA['activities']:
        used.update(activity['countries'])
    for event in DATA['events']:
        used.add(event['country'])
    for publication in DATA['publications']:
        used.update(publication['countries'])
    assert used <= set(COUNTRIES)


def test_hub_block_survives_normalisation():
    hub = R.clean_hub(DATA['hub'])
    assert hub['enabled'] is True
    assert [c['slug'] for c in hub['countries']] == COUNTRIES
    assert all(c['lat'] is not None and c['lon'] is not None for c in hub['countries'])
    assert len(hub['partners']) == 3 and hub['partners'][0]['featured'] and len(hub['partners'][0]['links']) == 3
    assert len(hub['story_ideas']) == 3 and len(hub['dataset_suggestions']) == 5
    assert len(hub['learning_highlights']) == 2 and len(hub['links']) == 4
    assert hub['intros']['footer_note']


def _image_urls(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('url', 'image', 'logo') and isinstance(item, str) and item.lower().endswith(('.jpg', '.png', '.webp')):
                yield item
            else:
                yield from _image_urls(item)
    elif isinstance(value, list):
        for item in value:
            yield from _image_urls(item)


def test_every_photo_is_in_the_repository_with_an_open_licence():
    """El repositorio es público: solo fotos de licencia abierta, con su crédito."""
    media = Path(__file__).parents[1] / 'public/initiative_media/gtnh'
    credits = (media / 'CREDITS.md').read_text(encoding='utf-8')
    urls = sorted(set(_image_urls({'details': DATA['details'], 'hub': DATA['hub']})))
    assert len(urls) == 9
    for url in urls:
        assert url.startswith('/initiative_media/gtnh/')
        name = url.rsplit('/', 1)[1]
        assert (media / name).is_file(), name
        row = next(line for line in credits.splitlines() if line.startswith('| `%s`' % name))
        assert re.search(r'CC BY(-SA)? \d\.\d|Public domain|Copernicus Sentinel data', row), row
        assert 'commons.wikimedia.org/wiki/File:' in row
    assert sorted(p.name for p in media.glob('*.jpg')) == [u.rsplit('/', 1)[1] for u in urls]
    text = json.dumps(DATA)
    assert 'upload:' not in text and 'image_files' not in DATA
    for stock in ('Shutterstock', 'Freepik', 'Unsplash', 'Ice Memory'):
        assert stock not in text


def test_publications_and_events_have_what_the_loader_needs():
    keys = [p['key'] for p in DATA['publications']]
    assert len(keys) == len(set(keys))
    for publication in DATA['publications']:
        assert publication['title'] and publication['authors'] and 1990 <= publication['year'] <= 2020
        assert publication['link'] == '' or publication['link'].startswith('https://usuarios.geofisica.unam.mx/')
        assert publication['language'] in ('en', 'es', 'fr')
    names = [e['name'] for e in DATA['events']]
    assert len(names) == len(set(names))
    for event in DATA['events']:
        assert re.match(r'^\d{4}-\d{2}-\d{2}$', event['start']) and event['title'] and event['location']
