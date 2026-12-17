"""El mapa de SWOT sólo aparece en la ficha pública prevista de producción."""
from pathlib import Path
import re
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader
import pytest

from ckanext.theme_ejemplo.resource_styles import present_resources


@pytest.fixture(scope='module')
def resources_template():
    templates = Path(__file__).parents[1] / 'templates'
    source = (templates / 'package/snippets/resources_list.html').read_text()
    # Sustituir la etiqueta de CKAN para renderizar ambos snippets sin el servidor.
    source = re.sub(r"{% snippet '([^']+)'[^%]*%}", r"{% include '\1' %}", source)
    return Environment(loader=FileSystemLoader(templates), autoescape=True).from_string(source)


@pytest.mark.parametrize('changes,expected_lang', [
    ({}, 'en'),
    ({'lang': 'es', 'site': 'https://ihp-wins.unesco.org/'}, 'es'),
    ({'lang': 'fr'}, 'en'),
    ({'name': 'other-dataset'}, None),
    ({'owner_org': 'other-owner'}, None),
    ({'site': 'https://data.dev-wins.com'}, None),
    ({'url_is_edit': True}, None),
    ({'is_activity_archive': True}, None),
])
def test_swot_world_scope(resources_template, changes, expected_lang):
    pkg = dict(id='test', name=changes.get('name', 'swot-world'),
               owner_org=changes.get('owner_org', 'dad0de3d-1482-4db5-a469-9a3b0bcdcf57'))
    helpers = SimpleNamespace(
        lang=lambda: changes.get('lang', 'en'),
        check_access=lambda *args: False,
        theme_ejemplo_resource_presentation=lambda pkg, resources, mode: present_resources(resources, [], mode=mode),
        url_for_static=lambda path: path, url_for=lambda *args, **kwargs: '/',
    )
    html = resources_template.render(
        pkg=pkg, resources=[], h=helpers, _=lambda text: text,
        config={'ckan.site_url': changes.get('site', 'https://ihp-wins.unesco.org')},
        url_is_edit=changes.get('url_is_edit', False),
        is_activity_archive=changes.get('is_activity_archive', False),
    )
    assert html.count('id="dataset-resources"') == 1
    if expected_lang:
        assert html.count('id="swot-viewer"') == 1
        assert 'src="/swot/?lang=%s"' % expected_lang in html
        assert 'href="/swot/?lang=%s"' % expected_lang in html
    else:
        assert 'swot-viewer' not in html
        assert 'swot-full' not in html
