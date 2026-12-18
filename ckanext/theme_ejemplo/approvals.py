"""Colab controla el acceso a cada cola y calcula los totales por petición."""
import logging

import ckan.plugins.toolkit as toolkit

log = logging.getLogger(__name__)


def get_review_queues():
    """Mostrar las colas autorizadas y separar registros y contenido de CS."""
    user = getattr(toolkit.g, 'userobj', None)
    if not user:
        return []
    h = toolkit.h
    reviews = []
    if 'colab_cs_review_queues' in h:
        try:
            reviews = [row for row in h.colab_cs_review_queues()
                       if user.sysadmin or row['count'] > 0]
        except Exception as exc:
            log.warning('Colab review counts unavailable: %s', type(exc).__name__)
    reviews.sort(key=lambda row: not row['count'])
    if not user.sysadmin:
        return reviews

    # El contador anterior de Colab incluye CS. Nunca sumar ambos.
    registrations = 'colab_non_cs_pending_count'
    if 'colab_cs_review_queues' not in h:
        registrations = 'colab_pending_count'
    other = []
    for key, helper, endpoint, icon, label in (
            ('users', registrations, 'colab.show_admin', 'fa-user-plus',
             toolkit._('User registrations')),
            ('citizen_science', 'csunesco_pending_count', 'csunesco.admin_dashboard',
             'fa-flask', toolkit._('Citizen Science content'))):
        if helper not in h:
            continue
        try:
            other.append(dict(id=key, label=label, url=h.url_for(endpoint),
                              icon=icon, count=int(h[helper]() or 0)))
        except Exception as exc:
            log.warning('Review queue %s unavailable: %s', key, type(exc).__name__)
    return reviews + sorted(other, key=lambda row: not row['count'])


def get_review_queues_total():
    return sum(queue['count'] for queue in get_review_queues())
