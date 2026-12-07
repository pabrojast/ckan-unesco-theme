"""Cobertura del contenido público, incluido el directorio y los controles de edición."""
import gettext
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader, nodes
from markupsafe import escape

THEME = Path(__file__).resolve().parents[1]
PAGE = 'citizen_science_portal/index.html'
SITE_NAME = 'IHP Water Information Network System (IHP-WINS)'
CARDS = [
    ('Citizens4Water platform',
     'Centralized digital database with citizen scientist initiatives for water management around the world.'),
    ('Citizen Science toolbox',
     'Mobile application and data portal for citizen science data collection and open access data visualization.'),
]


@pytest.mark.parametrize('locale', ['es', 'fr', 'ar'])
def test_public_and_configured_portal_text(locale):
    with (THEME / 'i18n' / locale / 'LC_MESSAGES' / 'ckanext-theme_ejemplo.mo').open('rb') as source:
        catalog = gettext.GNUTranslations(source)
    layout = '{% block title %}{% endblock %}{% block content %}{% endblock %}{% block flash %}{% endblock %}'
    env = Environment(autoescape=True, loader=ChoiceLoader([
        DictLoader({'page.html': layout}), FileSystemLoader(THEME / 'templates'),
    ]))
    tree = env.parse((THEME / 'templates' / PAGE).read_text())
    for call in tree.find_all(nodes.Call):
        if isinstance(call.node, nodes.Name) and call.node.name == '_':
            assert call.args[0].value in catalog._catalog

    custom = '50% <water>'
    cards = [dict(title=t, description=d, link='/projects') for t, d in CARDS + [(custom, custom)]]
    helpers = SimpleNamespace(lang=lambda: locale, url_for=lambda path, **kw: path,
                              url_for_static=lambda path: path, theme_ejemplo_translate_text=catalog.gettext)
    html = env.get_template(PAGE).render(h=helpers, g={'site_title': SITE_NAME}, config={},
                                         _=catalog.gettext, cards=cards, is_sysadmin=True)
    for source_text in [SITE_NAME, 'Edit Cards', *(value for card in CARDS for value in card)]:
        translated = catalog.gettext(source_text)
        assert translated != source_text
        assert escape(translated) in html
    assert html.count(escape(custom)) == 3
    assert custom not in html
