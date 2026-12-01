# -*- coding: utf-8 -*-
"""Las páginas del formato nuevo se pintan completas en el servidor: sin
JavaScript se leen todas las listas, y nada privado llega al HTML."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader

from ckanext.theme_ejemplo import initiative_hub_rules as R

ROOT = Path(__file__).parents[1]
DATA = json.loads((ROOT / 'data/initiatives/gtnh.json').read_text(encoding='utf-8'))
TITLES = {
    'argentina': 'Argentina', 'bolivia-plurinational-state-of-': 'Bolivia (Plurinational State of)',
    'brazil': 'Brazil', 'chile': 'Chile', 'colombia': 'Colombia', 'ecuador': 'Ecuador', 'mexico': 'Mexico',
    'peru': 'Peru', 'venezuela-bolivarian-republic-of-': 'Venezuela (Bolivarian Republic of)',
}


def _page(activities=None, join=None, can_manage=False, title='Working Group on Snow and Ice'):
    hub = R.clean_hub(DATA['hub'])
    countries = [dict(c, title=TITLES[c['slug']], image='', url='/group/' + c['slug']) for c in hub['countries']]
    people = [R.clean_associate(row) for row in DATA['associates']]
    sites = [dict(R.clean_site(row), id=row['key']) for row in DATA['sites']]
    if activities is None:
        rows = [dict(R.clean_activity(row), id=row['key'], ihpix_activity_id='') for row in DATA['activities']]
        activities = R.sort_activities([R.display_activity(row) for row in rows])
    dashboard = R.build_dashboard(countries, people, sites, activities)
    publications = [{'name': p['key'], 'title': p['title'], 'year': str(p['year']), 'authors': '; '.join(p['authors']),
                     'venue': p['venue'], 'areas': [TITLES[c] for c in p['countries']] or ['Regional'],
                     'link': p['link'], 'url': '/documents/' + p['key']} for p in DATA['publications']]
    represented = {p['country'] for p in people}
    type_labels = dict(R.ACTIVITY_TYPES)
    urls = {key: '/group/gtnh/' + key for key in ('activities', 'partners', 'manage', 'news', 'events',
                                                  'publications', 'members', 'stories')}
    urls.update(home='/group/gtnh', datasets='/group/gtnh?q=', report='/ihpix/report?initiative=gtnh')
    d = {
        'ini': {'lead': None, 'partners': []}, 'hub': hub, 'details': DATA['details'],
        'short_name': 'GTNH', 'title': title, 'title_accent': '(GTNH)',
        'summary': DATA['details']['tagline'], 'eyebrow': DATA['details']['eyebrow'],
        'hero_image': {'url': '/uploads/group/hero.jpg', 'alt': 'Glacier', 'credit': 'Photo: Shutterstock'},
        'about': {'title': 'About the Working Group', 'paragraphs': R.paragraphs(DATA['details']['why_text']),
                  'image': {'url': '', 'alt': '', 'credit': ''}, 'cards': DATA['details']['objectives']},
        'countries': countries, 'dashboard': dashboard, 'activities': activities,
        'type_labels': type_labels, 'role_labels': dict(R.ROLES), 'kind_labels': dict(R.SITE_KINDS),
        'stats': [{'value': len(activities), 'label': 'Public activities', 'href': '#locations'},
                  {'value': 0, 'label': 'Datasets', 'href': '#datasets'},
                  {'value': 0, 'label': 'News', 'href': '#news'},
                  {'value': 32, 'label': 'Publications', 'href': '#publications'},
                  {'value': 6, 'label': 'Named representatives', 'href': '#members'}],
        'datasets': [], 'datasets_count': 0, 'stories': [],
        'events_upcoming': [],
        'events_past': [{'title': e['title'], 'url': '/water-events/' + e['name'], 'year': e['start'][:4],
                         'when': '', 'location': e['location'], 'tag': e['subtitle'], 'summary': e['excerpt']}
                        for e in DATA['events']],
        'news': [], 'news_count': 0,
        'publications': publications, 'publications_count': 32,
        'publication_areas': sorted({a for p in publications for a in p['areas']}),
        'learning': [],
        'associates': [{'name': p['name'], 'role': p['role'], 'initials': R.initials(p['name']),
                        'country': p['country'], 'country_title': TITLES[p['country']],
                        'organization': p['organization']} for p in R.sort_associates(people)],
        'vacancies': {'coordinator': True, 'vice_coordinator': True,
                      'countries': [c['title'] for c in countries if c['slug'] not in represented]},
        'join': join or {'enabled': True, 'status': 'anonymous', 'url': '/group/gtnh/request-membership',
                         'login_url': '/user/login', 'review_url': '/group/gtnh/membership-requests',
                         'pending_count': 0},
        'can_manage': can_manage, 'can_contribute': False, 'urls': urls,
    }
    d['dashboard_json'] = R.script_json(dict(dashboard, labels={'types': type_labels}))
    return d


def _render(template, d, endpoint='group.read', user=None):
    env = Environment(loader=FileSystemLoader(str(ROOT / 'templates')), autoescape=True,
                      extensions=['jinja2.ext.i18n'])
    env.install_null_translations()

    def url_for(*args, **kwargs):
        return '/' + '/'.join(str(a).strip('/') for a in args) + ''.join('/%s' % v for v in kwargs.values())
    helpers = SimpleNamespace(
        theme_ejemplo_hub_data=lambda group: d, theme_ejemplo_hub_paragraphs=R.paragraphs,
        url_for=url_for, render_datetime=lambda value, *a: str(value),
        markdown_extract=lambda text, length=190: text[:length], dict_list_reduce=lambda rows, key: [],
    )
    return env.get_template(template).render(
        h=helpers, _=lambda text, **kw: text % kw if kw else text, c=SimpleNamespace(userobj=user),
        request=SimpleNamespace(endpoint=endpoint, path='/group/gtnh'),
        group_dict={'name': 'gtnh', 'id': 'g1', 'display_name': 'Working Group on Snow and Ice (GTNH)'})


def test_landing_shows_every_section_without_javascript():
    html = _render('initiative/hub/landing.html', _page())
    for section in ('about', 'locations', 'datasets', 'stories', 'events', 'news', 'publications', 'learning',
                    'members', 'contribute'):
        assert 'id="%s"' % section in html
    assert len(re.findall(r'class="inh-stat"', html)) == 5
    assert len(re.findall(r'<li data-inh-pub ', html)) == 32
    assert 'Showing 32 of 32 references' in html
    assert len(re.findall(r'<tr data-inh-activity ', html)) == 10
    assert 'Showing 10 of 10 public activities' in html
    assert len(re.findall(r'class="inh-timeline-when"', html)) == 6
    # Un botón y un panel por país, más el resumen
    assert len(re.findall(r'data-inh-country="[a-z-]+"', html)) == 9
    assert len(re.findall(r'data-inh-country-panel="[a-z-]+"', html)) == 9
    assert 'data-inh-country-panel=""' in html
    for site in ('Zongo Glacier', 'Popocatépetl glaciers', 'Valdivia, Chile'):
        assert site in html


def test_landing_names_representatives_and_marks_the_missing_ones():
    html = _render('initiative/hub/landing.html', _page())
    for name in ('Rodolfo Javier Iturraspe', 'Gino Casassa', 'Hugo Delgado Granados'):
        assert name in html
    assert 'Representative to be confirmed' in html
    assert 'Bolivia (Plurinational State of), Peru, Venezuela (Bolivarian Republic of)' in html
    assert 'National representatives to be confirmed.' in html
    assert html.count('To be confirmed by the group.') == 2


def test_dashboard_data_is_valid_json_that_cannot_close_the_script_tag():
    nasty = [R.display_activity({'id': 'x', 'ihpix_activity_id': '', 'public': True, 'activity_type': 'meeting',
                                 'title': '</script><script>alert(1)</script>', 'when_text': '2020',
                                 'countries': ['chile'], 'where_text': '<b>here</b> & there'})]
    html = _render('initiative/hub/landing.html', _page(activities=nasty))
    block = re.search(r'<script type="application/json" id="inh-dashboard-data">(.*?)</script>', html, re.S).group(1)
    assert '<' not in block and '>' not in block
    assert json.loads(block)['activities'][0]['title'] == '</script><script>alert(1)</script>'
    assert '<script>alert(1)</script>' not in html and '&lt;b&gt;here&lt;/b&gt; &amp; there' in html


def test_text_from_the_page_is_escaped():
    html = _render('initiative/hub/landing.html', _page(title='<img src=x onerror=alert(1)>'))
    assert '<img src=x' not in html and '&lt;img src=x onerror=alert(1)&gt;' in html


def test_join_button_follows_the_visitor():
    def join(status, **extra):
        state = {'enabled': True, 'status': status, 'url': '/group/gtnh/request-membership',
                 'login_url': '/user/login?came_from=x', 'review_url': '/group/gtnh/membership-requests',
                 'pending_count': 0}
        state.update(extra)
        return state
    assert 'Log in to join' in _render('initiative/hub/landing.html', _page(join=join('anonymous')))
    html = _render('initiative/hub/landing.html', _page(join=join('available')))
    assert 'href="/group/gtnh/request-membership">Join the group' in html
    assert 'Your request is awaiting review' in _render('initiative/hub/landing.html', _page(join=join('pending')))
    assert 'You are a member' in _render('initiative/hub/landing.html', _page(join=join('member')))
    html = _render('initiative/hub/landing.html', _page(join=join('admin', pending_count=3), can_manage=True))
    assert 'Review join requests (3)' in html and 'Manage initiative (3)' in html
    off = dict(join('off'), enabled=False)
    html = _render('initiative/hub/landing.html', _page(join=off))
    assert 'request-membership' not in html and 'Register' in html


def test_manage_link_is_only_for_administrators():
    assert 'Manage initiative' not in _render('initiative/hub/landing.html', _page())
    assert 'Manage initiative' in _render('initiative/hub/landing.html', _page(can_manage=True))


def test_activities_tab_lists_and_counts_activities():
    d = _page()
    html = _render('initiative/hub/activities.html', d, endpoint='theme_ejemplo.initiative_hub_activities')
    assert len(re.findall(r'<article class="inh-card inh-activity" data-inh-activity', html)) == 10
    assert 'Showing 10 of 10 public activities' in html
    assert 'Source: original GTNH site' in html
    assert len(re.findall(r'class="inh-step-n"', html)) == 3
    assert 'href="/ihpix/report?initiative=gtnh"' in html
    # Solo se ofrecen como filtro los países con actividades
    chips = re.findall(r'data-inh-country="([a-z-]+)"', html)
    assert 'colombia' not in chips and 'venezuela-bolivarian-republic-of-' not in chips and 'chile' in chips
    empty = _render('initiative/hub/activities.html', _page(activities=[]),
                    endpoint='theme_ejemplo.initiative_hub_activities')
    assert 'No public activities yet' in empty and 'data-inh-activity' not in empty


def test_partners_tab_shows_featured_partner_cards_and_links():
    html = _render('initiative/hub/partners.html', _page(), endpoint='theme_ejemplo.initiative_hub_partners')
    assert 'class="inh-partner-feature"' in html and 'IRD GREAT ICE' in html
    assert 'IHP-LAC (UNESCO)' in html and 'International Commission on Snow and Ice (ICSI)' in html
    assert html.count('usuarios.geofisica.unam.mx/popoc/colaboracion/GTNH/') == 3
    assert 'Sites of interest' in html and 'https://www.igsoc.org/journal/' in html
    assert 'Manage partners' not in html
    assert 'Manage partners' in _render('initiative/hub/partners.html', _page(can_manage=True),
                                        endpoint='theme_ejemplo.initiative_hub_partners')


def test_page_header_marks_the_current_tab():
    html = _render('initiative/hub/snippets/header.html', _page(), endpoint='theme_ejemplo.initiative_hub_activities')
    assert '<h1 id="inh-page-title">Activities</h1>' in html
    assert re.search(r'href="/group/gtnh/activities"\s+aria-current="page"', html)
    assert 'href="/group/gtnh#about"' in html and 'Report an activity' in html
    html = _render('initiative/hub/snippets/header.html', _page(), endpoint='theme_ejemplo.group_news')
    assert '<h1 id="inh-page-title">News</h1>' in html and 'Report an activity' not in html
    # La pestaña IHP-IX solo se ofrece con sesión iniciada
    assert 'IHP-IX' not in html
    logged = _render('initiative/hub/snippets/header.html', _page(), endpoint='theme_ejemplo.group_news',
                     user=SimpleNamespace(name='ana'))
    assert 'IHP-IX' in logged
