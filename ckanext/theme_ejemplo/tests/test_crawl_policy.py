"""Qué listados se indexan: la regla del meta robots y las de robots.txt.

Suite pura: no importa CKAN. La plantilla se lee como texto y el bloque
``meta`` se renderiza con Jinja a secas.
"""
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import pytest
from jinja2 import DictLoader, Environment

from ckanext.theme_ejemplo.crawl_policy import is_listing_path, listing_noindex

try:  # request.args es un MultiDict; sin werkzeug vale la lista de pares
    from werkzeug.datastructures import MultiDict
except ImportError:
    MultiDict = list

ROOT = Path(__file__).resolve().parents[1]
META = '<meta name="robots" content="noindex, nofollow" />'
# URL real que recorrían los crawlers.
CRAWLED = 'groups=montenegro&res_format=SHP&page=17&_groups_sort=name'


def args(query):
    return parse_qsl(query, keep_blank_values=True)


# ─── Parámetros ───────────────────────────────────────────────────────────


@pytest.mark.parametrize('query', [
    'groups=montenegro&res_format=SHP',
    'groups=montenegro&groups=serbia',
    'groups=a&tags=b&res_format=CSV&page=2',
    'q=water&groups=a&tags=b',
    CRAWLED,
    '_groups_sort=name',
    '_res_format_sort=count',
    '_groups_sort=',
    'groups=a&_groups_sort=name',
    'page=51',
    'groups=a&page=1000',
    'q=water&page=51',
    # Citizens4Water: valores repetidos de una faceta y facetas distintas.
    'country=AT&country=EC',
    'country=AT&topic=water&order=title',
])
def test_noindex(query):
    assert listing_noindex(args(query)) is True


@pytest.mark.parametrize('query', [
    '',
    'groups=montenegro',
    'res_format=SHP',
    'q=water',
    'q=water&sort=score+desc&page=3',
    'q=water&groups=montenegro',
    'groups=montenegro&page=2',
    'groups=montenegro&page=50',
    'groups=montenegro&sort=title_string+asc',
    'groups=montenegro&ext_bbox=1,2,3,4&ext_prev_extent=5,6,7,8',
    'groups=montenegro&_groups_limit=0',
    'groups=montenegro&_tags_limit=0&_res_format_limit=0',
    'groups=montenegro&tags=',
    'groups=&tags=',
    'page=50',
    'page=1',
    'page=',
    'page=abc',
    'page=-3',
    'sort=metadata_modified+desc',
    '_sort=name',
    'ext_bbox=1,2,3,4&ext_prev_extent=5,6,7,8',
    # Citizens4Water: ni su orden ni el parámetro que ignora son filtros.
    'country=AT&order=title',
    'topic=water&keywords=2026&q=rain',
    'order=title&page=2',
])
def test_stays_indexable(query):
    assert listing_noindex(args(query)) is False


def test_accepts_werkzeug_multidict():
    multidict = pytest.importorskip('werkzeug.datastructures').MultiDict
    assert listing_noindex(multidict(args('groups=a&groups=b'))) is True
    assert listing_noindex(multidict(args('groups=a&page=2'))) is False
    assert listing_noindex(multidict(args(CRAWLED))) is True


def test_accepts_plain_mappings_and_empty_input():
    assert listing_noindex({'groups': ['a', 'b']}) is True
    assert listing_noindex({'groups': 'a', 'tags': 'b'}) is True
    assert listing_noindex({'groups': 'a', 'page': 2}) is False
    assert listing_noindex({'page': 51}) is True
    assert listing_noindex({'groups': None, 'tags': 'b'}) is False
    assert listing_noindex(None) is False
    assert listing_noindex({}) is False


# ─── Rutas ────────────────────────────────────────────────────────────────


LISTINGS = [
    '/dataset', '/dataset/', '/documents', '/documents/', '/learning',
    '/learning/', '/group/montenegro', '/group/montenegro/',
    '/organization/unesco', '/organization/unesco/', '/es/dataset/',
    '/fr/documents', '/pt_BR/group/montenegro', '/zh_Hans_CN/learning/',
    '/citizens4water/projects', '/citizens4water/projects/',
    '/es/citizens4water/projects', '/citizens4water/organisations',
    '/fr/citizens4water/data', '/citizens4water/training_resources',
]
NOT_LISTINGS = [
    '/', '/es', '/es/', '/about', '/dataset/boreholes-kenya-rural-focus',
    '/es/dataset/boreholes-kenya-rural-focus',
    '/dataset/boreholes-kenya-rural-focus/resource/1234',
    '/documents/some-report', '/learning/some-course', '/group',
    '/organization', '/es/group/', '/group/montenegro/members',
    '/organization/unesco/people', '/user/someone', '/api/3/action/package_search',
    '/datasets', '/dataset-old', '', None,
    '/citizens4water', '/citizens4water/', '/citizens4water/about',
    '/citizens4water/project/some-project', '/citizens4water/login',
    '/es/citizens4water/data/some-dataset', '/citizens4water/projects/new',
]


@pytest.mark.parametrize('path', LISTINGS)
def test_listing_paths(path):
    assert is_listing_path(path) is True
    assert listing_noindex(args(CRAWLED), path) is True
    assert listing_noindex(args('groups=montenegro'), path) is False
    assert listing_noindex(args(''), path) is False


@pytest.mark.parametrize('path', NOT_LISTINGS)
def test_other_pages_never_get_noindex(path):
    assert is_listing_path(path) is False
    assert listing_noindex(args(CRAWLED), '' if path is None else path) is False


# ─── Etiqueta meta en base.html ───────────────────────────────────────────


def render_meta(query, path):
    """Renderiza el bloque ``meta`` real de base.html sobre un padre mínimo."""
    source = (ROOT / 'templates/base.html').read_text(encoding='utf-8')
    block = re.search(r'{% block meta %}.*?{% endblock %}', source, re.S).group(0)
    env = Environment(autoescape=True, loader=DictLoader({
        'core': '{% block meta %}<meta charset="utf-8" />{% endblock %}',
        'theme': '{% extends "core" %}' + block,
    }))
    return env.get_template('theme').render(
        h=SimpleNamespace(theme_ejemplo_listing_noindex=listing_noindex),
        request=SimpleNamespace(args=MultiDict(args(query)), path=path))


@pytest.mark.parametrize('query,path', [
    (CRAWLED, '/documents/'),
    ('groups=a&tags=b', '/dataset/'),
    ('_groups_sort=name', '/group/montenegro'),
    ('page=51', '/organization/unesco'),
    ('groups=a&tags=b', '/learning/'),
    ('country=AT&topic=water', '/citizens4water/projects'),
])
def test_meta_tag_on_filtered_listings(query, path):
    html = render_meta(query, path)
    assert html.count(META) == 1
    assert '<meta charset="utf-8" />' in html


@pytest.mark.parametrize('query,path', [
    ('', '/dataset/'),
    ('groups=montenegro', '/dataset/'),
    ('groups=montenegro&page=2', '/documents/'),
    ('q=water&sort=score+desc', '/learning/'),
    ('', '/group/montenegro'),
    ('res_format=SHP', '/organization/unesco'),
    ('', '/dataset/boreholes-kenya-rural-focus'),
    (CRAWLED, '/dataset/boreholes-kenya-rural-focus'),
    (CRAWLED, '/'),
    ('', '/citizens4water/projects'),
    ('country=AT', '/citizens4water/projects'),
    ('country=AT&topic=water', '/citizens4water/project/some-project'),
])
def test_no_meta_tag_elsewhere(query, path):
    html = render_meta(query, path)
    assert 'robots' not in html
    assert '<meta charset="utf-8" />' in html


def test_helper_used_by_base_html_is_registered():
    """Un helper desconocido tumba todas las páginas: base.html lo llama."""
    name = 'theme_ejemplo_listing_noindex'
    assert 'h.%s(request.args, request.path)' % name in (
        ROOT / 'templates/base.html').read_text(encoding='utf-8')
    assert "'%s': helpers.listing_noindex" % name in (
        ROOT / 'plugin.py').read_text(encoding='utf-8')
    assert 'from .crawl_policy import listing_noindex' in (
        ROOT / 'helpers.py').read_text(encoding='utf-8')


# ─── robots.txt ───────────────────────────────────────────────────────────


ROBOTS = ROOT / 'templates/home/robots.txt'
# Reglas del core 2.10 (ckan/templates/home/robots.txt), que llegan por super().
CORE_RULES = ['/dataset/rate/', '/revision/', '/dataset/*/history', '/api/']


def theme_rules():
    return re.findall(r'^Disallow: (\S+)$', ROBOTS.read_text(encoding='utf-8'), re.M)


def crawlable(url):
    """Coincidencia de Google y Bing: prefijo, ``*`` comodín y ``$`` final.

    Aquí no hay reglas ``Allow``, así que basta una coincidencia para vetar.
    """
    for rule in CORE_RULES + theme_rules():
        pattern = '.*'.join(re.escape(part) for part in rule.rstrip('$').split('*'))
        if re.match(pattern + ('$' if rule.endswith('$') else ''), url):
            return False
    return True


DISALLOWED = [
    '/documents/?' + CRAWLED,
    '/dataset/?_groups_sort=name',
    '/dataset?_groups_sort=count',
    '/es/dataset/?_res_format_sort=name',
    '/dataset/?groups=montenegro&_groups_sort=name',
    '/organization/unesco?_tags_sort=count',
    '/dataset?groups=montenegro&res_format=SHP',
    '/dataset/?groups=montenegro&res_format=SHP',
    '/documents?groups=montenegro&res_format=PDF',
    '/documents/?groups=montenegro&res_format=PDF',
    '/learning?level=basic&language=es',
    '/learning/?level=basic&language=es',
    '/group/montenegro?res_format=SHP&tags=water',
    '/group/montenegro/?res_format=SHP&tags=water',
    '/organization/unesco?res_format=SHP&tags=water',
    '/es/dataset?groups=montenegro&res_format=SHP',
    '/es/dataset/?groups=montenegro&res_format=SHP',
    '/fr/documents?groups=montenegro&res_format=PDF',
    '/fr/documents/?groups=montenegro&res_format=PDF',
    '/es/learning?level=basic&language=es',
    '/es/learning/?level=basic&language=es',
    '/pt_BR/group/montenegro?res_format=SHP&tags=water',
    '/zh_Hans_CN/organization/unesco?res_format=SHP&tags=water',
    '/dataset/rate/5',
    '/dataset/boreholes-kenya-rural-focus/history',
    '/api/3/action/package_search?q=water',
    '/citizens4water/projects?country=AT&topic=water',
    '/citizens4water/projects/?country=AT&country=EC',
    '/es/citizens4water/projects?country=AT&country=EC',
    '/citizens4water/organisations?country=AT&page=2',
    '/dataset/?_tags_limit=0',
    '/es/documents/?_res_format_limit=0',
    '/group/montenegro?_facet_operator=OR',
    '/es/dataset/?_facet_operator=AND',
]
CRAWLABLE = [
    '/', '/es/', '/about', '/dataset', '/dataset/', '/es/dataset/',
    '/dataset/?groups=montenegro',
    '/dataset?res_format=SHP',
    '/es/dataset/?groups=montenegro',
    '/dataset/?page=2',
    '/dataset/?q=water',
    '/dataset/?sort=title_string+asc',
    '/documents/', '/documents/?groups=montenegro',
    '/learning/', '/es/learning/?level=basic',
    '/group/montenegro', '/group/montenegro?res_format=SHP',
    '/es/group/montenegro?res_format=SHP',
    '/organization/unesco', '/organization/unesco?page=3',
    '/dataset/boreholes-kenya-rural-focus',
    '/es/dataset/boreholes-kenya-rural-focus',
    '/dataset/boreholes-kenya-rural-focus/resource/1234',
    '/dataset/boreholes-kenya-rural-focus?activity_id=1&x=2',
    '/documents/some-report',
    '/group', '/organization', '/memberstates',
    '/citizens4water/', '/citizens4water/projects',
    '/es/citizens4water/projects', '/citizens4water/projects?country=AT',
    '/citizens4water/projects?page=2',
    '/citizens4water/project/some-project',
    '/citizens4water/login?came_from=%2Fcitizens4water%2Fprojects',
]


@pytest.mark.parametrize('url', DISALLOWED)
def test_robots_disallows(url):
    assert crawlable(url) is False


@pytest.mark.parametrize('url', CRAWLABLE)
def test_robots_keeps_crawlable(url):
    assert crawlable(url) is True


def test_robots_template_keeps_core_rules_and_plain_syntax():
    text = ROBOTS.read_text(encoding='utf-8')
    assert text.startswith('{% ckan_extends %}')
    block = re.search(r'{% block all_user_agents -%}\n(.*?)\n{%- endblock %}', text, re.S).group(1)
    lines = block.split('\n')
    assert lines[0] == '{{ super() }}'
    # Sin líneas en blanco: hay parsers que cierran el grupo en la primera.
    assert all(line.startswith(('# ', 'Disallow: /')) for line in lines[1:])
    rules = theme_rules()
    assert len(rules) == len(set(rules)) == 24
    # Solo los comodines que entienden Google y Bing.
    assert all(re.fullmatch(r'/[A-Za-z0-9_/*?&=]*', rule) for rule in rules)


# ─── Enlaces que no deben seguir los buscadores ───────────────────────────


class RecordingPage:
    """Sustituto de ckan.lib.pagination.Page: guarda cómo se pidió el pager."""

    def __init__(self):
        self.calls = []

    def pager(self, **kwargs):
        self.calls.append(kwargs)
        return ''


@pytest.mark.parametrize('query,nofollow', [
    ('', False),
    ('page=3', False),
    ('groups=montenegro', True),
    ('groups=montenegro&page=3', True),
    ('q=water', True),
    ('sort=title_string+asc&page=2', True),
])
def test_listing_pager_only_asks_not_to_follow_filtered_pages(query, nofollow):
    source = (ROOT / 'templates/snippets/listing_pager.html').read_text(encoding='utf-8')
    page = RecordingPage()
    Environment(autoescape=True).from_string(source).render(
        page=page, q='water',
        # Solo se miran los nombres de los parámetros: basta un dict.
        request=SimpleNamespace(args=dict(args(query))))
    assert len(page.calls) == 1
    assert page.calls[0]['q'] == 'water'
    assert (page.calls[0].get('link_attr', {}).get('rel') == 'nofollow') is nofollow
    if nofollow:  # la clase es la que Bootstrap necesita para dar estilo
        assert page.calls[0]['link_attr']['class'] == 'page-link'


@pytest.mark.parametrize('template', [
    'templates/package/search.html', 'templates/group/read.html',
    'templates/organization/read.html'])
def test_listings_use_the_listing_pager(template):
    source = (ROOT / template).read_text(encoding='utf-8')
    block = re.search(r'{% block page_pagination %}(.*?){% endblock %}', source, re.S).group(1)
    assert "{% snippet 'snippets/listing_pager.html', page=page, q=q %}" in block


def test_active_filter_pills_are_not_followed():
    """El bloque del core, con rel="nofollow" en el enlace que quita un filtro."""
    source = (ROOT / 'templates/snippets/search_form.html').read_text(encoding='utf-8')
    assert source.startswith('{% ckan_extends %}')
    block = re.search(r'{% block search_facets %}.*?{% endblock %}', source, re.S).group(0)
    env = Environment(autoescape=True, loader=DictLoader({
        'core': '<form>{% block search_facets %}{% endblock %}</form>',
        'theme': '{% extends "core" %}' + block,
    }))
    facets = {
        'fields': {'groups': ['montenegro', 'serbia'], 'res_format': ['SHP']},
        'search': {}, 'titles': {'groups': 'Groups', 'res_format': 'Formats'},
        'translated_fields': {},
        'remove_field': lambda field, value: '/dataset/?without=%s:%s' % (field, value),
    }
    html = env.get_template('theme').render(
        facets=facets, _=lambda text: text,
        h=SimpleNamespace(list_dict_filter=lambda items, key, label, value: value))
    links = re.findall(r'<a [^>]*>', html)
    removers = [link for link in links if 'class="remove"' in link]
    assert len(removers) == 3
    assert all('rel="nofollow"' in link for link in removers)
    assert 'href="/dataset/?without=groups:serbia"' in html
    without_filters = env.get_template('theme').render(facets=None, _=str, h=None)
    assert '<a' not in without_filters and 'filter-list' not in without_filters
