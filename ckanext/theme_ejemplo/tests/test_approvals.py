"""Permisos, enlaces y totales en la campana de Colab."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import Environment

from ckanext.theme_ejemplo import approvals


class Helpers(dict):
    __getattr__ = dict.__getitem__


@pytest.fixture
def portal(monkeypatch):
    actor = SimpleNamespace(id='admin', sysadmin=True)
    tabs = ['managers', 'joins', 'projects', 'manager_joins']
    live = [dict(id='colab_' + tab, tab=tab, label=tab, icon='fa-users', count=count,
                 url='/colab/admin?tab=' + tab) for tab, count in zip(tabs, [2, 1, 3, 0])]
    helpers = Helpers(colab_pending_count=lambda: 99,
                      colab_non_cs_pending_count=lambda: 1,
                      colab_cs_review_queues=lambda: live,
                      csunesco_pending_count=lambda: 4,
                      url_for=lambda endpoint: '/' + endpoint,
                      get_review_queues=approvals.get_review_queues)
    monkeypatch.setattr(approvals.toolkit, 'g', SimpleNamespace(userobj=actor))
    monkeypatch.setattr(approvals.toolkit, 'h', helpers)
    monkeypatch.setattr(approvals.toolkit, '_', lambda value: value)
    return actor, live, helpers


def render(helpers):
    root = Path(approvals.__file__).parent / 'templates'
    source = (root / 'snippets' / 'approvals_dropdown.html').read_text()
    return Environment(autoescape=True).from_string(source).render(h=helpers, _=lambda value: value)


def test_bell_lists_each_link_once_and_excludes_legacy_total(portal):
    _, live, helpers = portal
    html = render(helpers)
    assert 'class="wins-total">11<' in html
    assert all(html.count('href="' + entry['url'] + '"') == 1 for entry in live)
    assert html.index('colab_projects') < html.index('colab_manager_joins')
    assert 'href="/colab.show_admin"' in html
    live[1]['count'] = 0
    assert approvals.get_review_queues_total() == 10


def test_scoped_reviewer_never_sees_admin_totals(portal):
    actor, live, helpers = portal
    actor.sysadmin = False
    live[:] = [live[1]]
    assert approvals.get_review_queues() == live
    assert 'class="wins-total">1<' in render(helpers)
    live[0]['count'] = 0
    assert not render(helpers).strip()


def test_legacy_colab_falls_back_to_aggregate(portal):
    _, _, helpers = portal
    del helpers['colab_cs_review_queues'], helpers['colab_non_cs_pending_count']
    del helpers['csunesco_pending_count']
    assert approvals.get_review_queues_total() == 99
    assert len(approvals.get_review_queues()) == 1


def test_no_plugin_or_no_login_hides_the_bell(portal):
    assert approvals.get_review_queues_total() == 11
    approvals.toolkit.g.userobj = None
    assert approvals.get_review_queues() == []
    approvals.toolkit.g.userobj = SimpleNamespace(sysadmin=True)
    portal[2].clear()
    assert approvals.get_review_queues() == []


def test_failed_count_does_not_take_down_the_header(portal):
    def down():
        raise RuntimeError('offline')
    portal[2]['colab_cs_review_queues'] = down
    assert approvals.get_review_queues_total() == 5


def test_header_includes_bell_before_admin_only_links():
    header = (Path(approvals.__file__).parent / 'templates' / 'header.html').read_text()
    assert header.index('snippets/approvals_dropdown.html') < header.index('c.userobj.sysadmin')
    assert "title=\"{{ _('Approval Workflow') }}\"" not in header
