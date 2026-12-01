# -*- coding: utf-8 -*-
"""Reglas puras del formato nuevo de página de iniciativa (initiative_hub_rules)."""
import pytest

from ckanext.theme_ejemplo import initiative_hub_rules as R


def _person(**kw):
    data = {'name': 'Ana Pérez', 'role': 'member', 'country': '', 'organization': 'UNAM'}
    data.update(kw)
    return data


def test_associate_needs_a_name_and_a_known_role():
    with pytest.raises(R.Invalid) as error:
        R.clean_associate({'name': '  ', 'role': 'president'})
    assert set(error.value.errors) == {'name', 'role'}


def test_national_representative_needs_a_country():
    with pytest.raises(R.Invalid) as error:
        R.clean_associate(_person(role='national_representative'))
    assert 'country' in error.value.errors
    clean = R.clean_associate(_person(role='national_representative', country='chile'))
    assert clean['country'] == 'chile' and clean['public'] is True


def test_associate_email_is_validated_and_text_is_trimmed():
    with pytest.raises(R.Invalid):
        R.clean_associate(_person(email='not-an-email'))
    clean = R.clean_associate(_person(name='  Hugo\n Delgado  ', email='h@example.org', public='0'))
    assert clean['name'] == 'Hugo Delgado' and clean['email'] == 'h@example.org' and clean['public'] is False


def test_one_representative_per_country_and_one_coordinator():
    rows = [
        _person(id='1', role='national_representative', country='chile', name='A'),
        _person(id='2', role='national_representative', country='peru', name='B'),
        _person(id='3', role='coordinator', name='C'),
    ]
    assert R.roster_conflicts(rows) == []
    assert R.conflicts_with(_person(role='national_representative', country='chile', name='D'), rows)
    assert R.conflicts_with(_person(role='coordinator', name='E'), rows)
    assert not R.conflicts_with(_person(role='vice_coordinator', name='F'), rows)
    assert not R.conflicts_with(_person(role='member', name='G'), rows)
    # Editar la misma fila no choca consigo misma
    assert not R.conflicts_with(_person(id='1', role='national_representative', country='chile', name='A2'),
                                rows, ignore_id='1')


def test_roster_order_is_by_role_then_position():
    rows = [_person(name='Z', role='member'), _person(name='Rep', role='national_representative', country='peru'),
            _person(name='Vice', role='vice_coordinator'), _person(name='Coord', role='coordinator')]
    assert [r['name'] for r in R.sort_associates(rows)] == ['Coord', 'Vice', 'Rep', 'Z']


def test_initials_skip_titles():
    assert R.initials('Dr. Gino Casassa') == 'GC'
    assert R.initials('Rodolfo Javier Iturraspe') == 'RJ'
    assert R.initials('Rafael da Rocha Ribeiro') == 'RR'
    assert R.initials('de la') == 'DL'
    assert R.initials('') == '?'


def test_site_coordinates_and_kind_are_checked():
    with pytest.raises(R.Invalid) as error:
        R.clean_site({'name': 'Zongo', 'kind': 'lake', 'lat': '95', 'lon': 'x', 'url': 'javascript:alert(1)'})
    assert set(error.value.errors) == {'kind', 'lat', 'lon', 'url'}
    clean = R.clean_site({'name': 'Zongo Glacier', 'lat': '-16.27', 'lon': -68.17, 'country': 'bolivia-plurinational-state-of-'})
    assert clean['kind'] == 'site' and clean['label'] == 'Zongo Glacier'
    assert (clean['lat'], clean['lon']) == (-16.27, -68.17)


def test_safe_url_only_accepts_http_and_local_paths():
    assert R.safe_url('https://example.org/a.pdf') == 'https://example.org/a.pdf'
    assert R.safe_url('/uploads/group/x.jpg') == '/uploads/group/x.jpg'
    for bad in ('javascript:alert(1)', '//evil.example', 'data:text/html,x', 'ftp://x', 'upload:hero.webp'):
        assert R.safe_url(bad) == ''


def test_activity_validation_and_year():
    with pytest.raises(R.Invalid) as error:
        R.clean_activity({'title': '', 'activity_type': 'party', 'start_date': '2007-13-40',
                          'end_date': 'soon'})
    assert set(error.value.errors) == {'title', 'activity_type', 'start_date', 'end_date'}
    with pytest.raises(R.Invalid) as error:
        R.clean_activity({'title': 'X', 'start_date': '2007-05-20', 'end_date': '2007-05-14'})
    assert 'end_date' in error.value.errors
    clean = R.clean_activity({'title': 'GREAT ICE', 'activity_type': 'monitoring', 'when_text': 'Since 1991',
                              'countries': ['peru', 'ecuador', 'peru', 'Not A Slug']})
    assert clean['countries'] == ['peru', 'ecuador']
    assert R.activity_year(clean) == 1991
    assert R.activity_year({'start_date': '2007-05-14', 'when_text': 'May 2006'}) == 2007
    assert R.activity_year({'when_text': 'About 20 years of records'}) is None


def test_ihpix_type_mapping():
    assert R.ihpix_type({'knowledge_activity_type': 'Workshop or physical/online training course'}) == 'training'
    assert R.ihpix_type({'training_type': 'Manual'}) == 'training'
    assert R.ihpix_type({'knowledge_activity_type': 'International Conference'}) == 'meeting'
    assert R.ihpix_type({'scientific_product_type': 'Dataset'}) == 'monitoring'
    assert R.ihpix_type({}) == 'other'


def _link(**kw):
    row = {'id': 'l1', 'ihpix_activity_id': 'a1', 'public': True, 'activity_type': ''}
    row.update(kw)
    return row


def test_ihpix_pointer_is_shown_only_when_published_and_public():
    activity = {'status': 'published', 'title': 'Snow course', 'start_date': '2026-03-01', 'end_date': '2026-03-05',
                'country': 'chile', 'member_states': ['peru', 'chile'], 'institution': 'CECS',
                'description': 'Field course', 'training_type': 'Physical training course'}
    shown = R.display_activity(_link(), activity, '/ihpix/activities/a1')
    assert shown['origin'] == 'ihpix' and shown['activity_type'] == 'training'
    assert shown['countries'] == ['chile', 'peru'] and shown['year'] == 2026
    assert shown['url'] == '/ihpix/activities/a1' and shown['source'] == 'IHP-IX'
    assert R.display_activity(_link(public=False), activity) is None
    assert R.display_activity(_link(), dict(activity, status='pending')) is None
    assert R.display_activity(_link(), dict(activity, status='draft')) is None
    assert R.display_activity(_link(), None) is None
    # El admin puede corregir el tipo en el enlace
    assert R.display_activity(_link(activity_type='meeting'), activity)['activity_type'] == 'meeting'


def test_own_record_is_shown_only_when_public():
    row = {'id': 'r1', 'ihpix_activity_id': '', 'public': True, 'activity_type': 'meeting', 'title': 'Founding meeting',
           'when_text': 'March 2003', 'where_text': 'Valdivia, Chile', 'countries': ['chile'], 'summary': 's',
           'source': 'original GTNH site', 'url': '', 'start_date': '', 'end_date': ''}
    shown = R.display_activity(row)
    assert shown['origin'] == 'own' and shown['year'] == 2003 and shown['source'] == 'original GTNH site'
    assert R.display_activity(dict(row, public=False)) is None


def test_activities_are_sorted_newest_first_with_undated_last():
    rows = [{'title': 'old', 'year': 2003}, {'title': 'none', 'year': None}, {'title': 'new', 'year': 2007}]
    assert [a['title'] for a in R.sort_activities(rows)] == ['new', 'old', 'none']


def test_hub_block_is_normalised_and_never_fails():
    assert R.clean_hub(None)['enabled'] is False
    assert R.clean_hub('garbage')['accent'] == R.DEFAULT_ACCENT
    hub = R.clean_hub({
        'enabled': 'true', 'accent': 'red',
        'countries': [{'slug': 'chile', 'note': 'x', 'lat': -35.7, 'lon': -71.5}, 'peru', {'slug': 'chile'},
                      {'slug': 'Not A Slug'}, {'slug': 'ecuador', 'lat': 500, 'lon': 1}],
        'partners': [{'name': 'IRD', 'url': 'javascript:1', 'logo': '/uploads/group/l.png', 'featured': 1,
                      'links': [{'label': 'A', 'url': 'https://a.example'}, {'label': '', 'url': 'https://b.example'}]},
                     {'name': ''}],
        'links': [{'label': 'IGS', 'url': 'https://www.igsoc.org/'}, {'label': 'bad', 'url': 'mailto:x@y.z'}],
        'story_ideas': [{'title': 'T', 'text': 'x', 'image': 'upload:story.webp'}, {'text': 'no title'}],
        'intros': {'news': 'Hello', 'unknown': 'dropped'},
    })
    assert hub['enabled'] is True and hub['accent'] == R.DEFAULT_ACCENT
    assert [c['slug'] for c in hub['countries']] == ['chile', 'peru', 'ecuador']
    assert (hub['countries'][0]['lat'], hub['countries'][0]['lon']) == (-35.7, -71.5)
    assert hub['countries'][2]['lat'] is None and hub['countries'][2]['lon'] is None
    assert len(hub['partners']) == 1 and hub['partners'][0]['url'] == '' and hub['partners'][0]['featured'] is True
    assert hub['partners'][0]['links'] == [{'label': 'A', 'url': 'https://a.example'}]
    assert hub['links'] == [{'label': 'IGS', 'url': 'https://www.igsoc.org/'}]
    assert len(hub['story_ideas']) == 1 and hub['story_ideas'][0]['image'] == ''
    assert hub['intros']['news'] == 'Hello' and 'unknown' not in hub['intros']
    # Normalizar dos veces da lo mismo
    assert R.clean_hub(hub) == hub


def _dashboard():
    countries = [
        {'slug': 'chile', 'title': 'Chile', 'lat': -35.7, 'lon': -71.5, 'note': 'Founded in Valdivia.'},
        {'slug': 'peru', 'title': 'Peru', 'lat': None, 'lon': None},
        {'slug': 'colombia', 'title': 'Colombia', 'lat': None, 'lon': None},
    ]
    associates = [
        {'role': 'national_representative', 'country': 'chile', 'name': 'Gino Casassa', 'organization': 'CECS'},
        {'role': 'national_representative', 'country': 'mexico', 'name': 'Hugo Delgado', 'organization': 'UNAM'},
        {'role': 'member', 'country': 'peru', 'name': 'Someone', 'organization': ''},
    ]
    sites = [
        {'id': 's1', 'kind': 'site', 'name': "O'Higgins", 'label': "O'Higgins", 'country': 'chile', 'lat': -48.9, 'lon': -73.0},
        {'id': 's2', 'kind': 'venue', 'name': 'Huaraz', 'label': 'Huaraz 2004', 'country': 'peru', 'lat': -9.53, 'lon': -77.53},
        {'id': 's3', 'kind': 'venue', 'name': 'Valdivia', 'label': 'Valdivia 2003', 'country': 'chile', 'lat': -39.81, 'lon': -73.25},
    ]
    activities = [
        {'id': 'a1', 'activity_type': 'meeting', 'countries': ['chile'], 'year': 2003, 'title': 'Founding meeting'},
        {'id': 'a2', 'activity_type': 'meeting', 'countries': ['peru'], 'year': 2004, 'title': 'Second workshop'},
        {'id': 'a3', 'activity_type': 'monitoring', 'countries': ['peru', 'ecuador'], 'year': 1991, 'title': 'GREAT ICE'},
        {'id': 'a4', 'activity_type': 'monitoring', 'countries': [], 'year': None, 'title': 'Undated'},
    ]
    return R.build_dashboard(countries, associates, sites, activities)


def test_dashboard_totals_and_per_country_figures():
    dash = _dashboard()
    assert dash['kpis'] == {'activities': 4, 'countries': 3, 'sites': 1, 'venues': 2, 'representatives': 2}
    chile, peru, colombia = dash['countries']
    assert chile['representative'] == {'name': 'Gino Casassa', 'organization': 'CECS'}
    assert peru['representative'] is None and colombia['representative'] is None
    assert chile['count'] == 1 and peru['count'] == 2 and colombia['count'] == 0
    assert [dash['sites'][i]['name'] for i in chile['sites']] == ["O'Higgins", 'Valdivia']
    assert [dash['activities'][i]['id'] for i in peru['activities']] == ['a2', 'a3']
    assert dash['types'] == [{'code': 'meeting', 'count': 2}, {'code': 'monitoring', 'count': 2}]
    assert dash['years'] == [{'year': 1991, 'count': 1}, {'year': 2003, 'count': 1}, {'year': 2004, 'count': 1}]


def test_country_without_coordinates_uses_the_centre_of_its_sites():
    dash = _dashboard()
    chile, peru, colombia = dash['countries']
    assert (chile['lat'], chile['lon']) == (-35.7, -71.5)
    assert (peru['lat'], peru['lon']) == (-9.53, -77.53)
    assert colombia['lat'] is None and colombia['lon'] is None


def test_filter_matches_the_browser_filter():
    activities = _dashboard()['activities']
    assert [a['id'] for a in R.filter_activities(activities, activity_type='meeting')] == ['a1', 'a2']
    assert [a['id'] for a in R.filter_activities(activities, country='peru')] == ['a2', 'a3']
    assert [a['id'] for a in R.filter_activities(activities, 'monitoring', 'peru')] == ['a3']
    assert len(R.filter_activities(activities)) == 4


def test_landing_searches_are_marked_so_the_group_filter_keeps_their_documents():
    """En /group/<name> el tema añade -type:documents a toda búsqueda; las de
    la portada llevan una marca y esa regla las deja pasar."""
    assert R.is_hub_search({'fq': 'groups:"gtnh" +type:documents', 'extras': R.hub_search_extras()})
    assert not R.is_hub_search({'fq': 'groups:"gtnh"'})
    assert not R.is_hub_search({'fq': '', 'extras': {}})
    assert not R.is_hub_search({'extras': 'ext_initiative_hub'})
    assert not R.is_hub_search(None)
    # CKAN solo acepta en extras las claves que empiezan por ext_
    assert all(key.startswith('ext_') for key in R.hub_search_extras())
