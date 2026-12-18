"""Integración del panel de C4W con la ficha pública de GEMStat en IHP-WINS."""
from pathlib import Path
import re
from types import SimpleNamespace

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
import pytest

from ckanext.theme_ejemplo.resource_styles import present_resources


GEMSTAT = {
    'id': 'c241b776-fa89-4764-ac25-3fbc46094d8a',
    'name': 'unep-gems-water-global-freshwater-quality-archive',
    'owner_org': '8cbb2569-aa6c-4d92-b6c6-957398ad988a',
    'state': 'active',
    'private': False,
}


@pytest.fixture(scope='module')
def template():
    root = Path(__file__).parents[1] / 'templates'
    replacements = {
        'c4w/snippets/dashboard_shell.html': (
            '<div data-c4w-dashboard data-lang="{{ lang }}" data-bundle-base="{{ bundle_base }}" '
            'data-slug="{{ dataset.slug }}"></div>'
        ),
        'package/snippets/resource_item.html': '<li>{{ res.name }}</li>',
    }
    # Emular el paso de argumentos de la etiqueta de CKAN y el contrato del plugin.
    for name in ('resources_list', 'gemstat'):
        path = 'package/snippets/%s.html' % name
        source = (root / path).read_text()
        source = re.sub(r"{% snippet '([^']+)',\s*(.*?) %}",
                        r"{% with \2 %}{% include '\1' %}{% endwith %}", source, flags=re.S)
        replacements[path] = re.sub(r"{% snippet '([^']+)' %}", r"{% include '\1' %}", source)
    loader = ChoiceLoader([DictLoader(replacements), FileSystemLoader(root)])
    return Environment(loader=loader, autoescape=True).get_template('package/snippets/resources_list.html')


def render(template, lang='en', changes=None, site='https://ihp-wins.unesco.org', **options):
    def c4w_url(endpoint, slug, **kwargs):
        assert slug == 'gemstat'
        suffix = {'dataset_detail': '', 'dataset_dashboard': '/dashboard',
                  'dataset_bundle': '/bundle/' + kwargs.get('name', '')}
        return '/' + lang + '/citizens4water/data/' + slug + suffix[endpoint]

    helpers = SimpleNamespace(
        lang=lambda: lang, c4w_url=c4w_url,
        c4w_dashboard_asset=lambda name: '/c4w/dashboard/' + name + '?v=build',
        check_access=lambda *args: False,
        theme_ejemplo_resource_presentation=lambda pkg, resources, mode: present_resources(resources, [], mode=mode),
        url_for_static=lambda path: path, url_for=lambda *args, **kwargs: '/',
    )
    return template.render(
        pkg=dict(GEMSTAT, **(changes or {})),
        resources=[{'name': 'CSV %s' % i, 'id': str(i), 'format': 'CSV'} for i in range(39)],
        h=helpers, _=lambda text: text, config={'ckan.site_url': site},
        url_is_edit=options.get('url_is_edit', False),
        is_activity_archive=options.get('is_activity_archive', False),
    )


@pytest.mark.parametrize('lang,label', [
    ('en', 'Full screen'), ('es', 'Pantalla completa'), ('fr', 'Plein écran'), ('ar', 'ملء الشاشة'),
])
def test_gemstat_dashboard(template, lang, label):
    html = render(template, lang, site='https://ihp-wins.unesco.org/')
    assert html.count('data-c4w-dashboard') == 1
    assert html.count('id="gemstat-panel"') == 1
    assert html.index('id="gemstat-panel"') < html.index('id="dataset-resources"')
    assert 'data-total="39"' in html and 'id="resources-search"' in html
    assert 'href="#dataset-resources"' in html and 'swot-viewer' not in html
    assert 'data-lang="%s"' % lang in html and 'data-slug="gemstat"' in html
    base = '/%s/citizens4water/data/gemstat' % lang
    assert 'href="%s"' % base in html and 'href="%s/dashboard"' % base in html
    assert 'data-bundle-base="%s/bundle/"' % base in html
    assert html.count('c4w-dashboard.js?v=build') == html.count('c4w-dashboard.css?v=build') == 1
    assert label in html and 'requestFullscreen' in html


@pytest.mark.parametrize('options', [
    {'changes': {'id': 'other'}}, {'changes': {'owner_org': 'other'}}, {'changes': {'name': 'other'}},
    {'changes': {'state': 'deleted'}}, {'changes': {'private': True}}, {'site': 'https://data.dev-wins.com'},
    {'url_is_edit': True}, {'is_activity_archive': True},
])
def test_other_pages_unchanged(template, options):
    html = render(template, **options)
    assert 'gemstat-panel' not in html and 'c4w-dashboard' not in html
    assert html.count('id="dataset-resources"') == 1
