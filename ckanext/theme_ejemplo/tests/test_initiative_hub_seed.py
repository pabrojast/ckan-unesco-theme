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


def test_images_are_not_in_the_repository():
    """El repositorio es público: las fotos del diseño se suben al desplegar."""
    text = json.dumps(DATA)
    placeholders = set(re.findall(r'upload:([a-z0-9.\-]+)', text))
    assert placeholders == set(DATA['image_files'])
    assert not (Path(__file__).parents[1] / 'public/initiatives').exists()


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
