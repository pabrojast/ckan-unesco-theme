# =============================================================================
# Initiative hub: tablas del formato nuevo de página de iniciativa.
#
# Tres tablas aditivas, todas por id de grupo CKAN (la iniciativa):
#   initiative_associate  nómina de asociados (personas con rol, con o sin cuenta)
#   initiative_site       sitios de trabajo y sedes, con coordenadas
#   initiative_activity   registro de actividades: un puntero a una actividad
#                         IHP-IX o un registro propio de la iniciativa
# `key` es la clave estable de las cargas repetibles (initiative_hub_import).
# Las reglas están en initiative_hub_rules.py; permisos y acciones, en
# initiative_hub.py.
# =============================================================================
import datetime as dt
import json
import uuid

import sqlalchemy as sa
import ckan.model as model

metadata = sa.MetaData()


def _common():
    return [
        sa.Column('id', sa.UnicodeText, primary_key=True),
        sa.Column('group_id', sa.UnicodeText, nullable=False, index=True),
        sa.Column('key', sa.UnicodeText, nullable=False, default=''),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.Column('updated_by', sa.UnicodeText, nullable=False, default=''),
    ]


associates = sa.Table(
    'initiative_associate', metadata, *_common(),
    sa.Column('name', sa.UnicodeText, nullable=False),
    sa.Column('role', sa.UnicodeText, nullable=False, default='member'),
    sa.Column('country', sa.UnicodeText, nullable=False, default=''),
    sa.Column('organization', sa.UnicodeText, nullable=False, default=''),
    sa.Column('email', sa.UnicodeText, nullable=False, default=''),
    sa.Column('user_id', sa.UnicodeText, nullable=False, default=''),
    sa.Column('public', sa.Boolean, nullable=False, default=True),
    sa.Column('position', sa.Integer, nullable=False, default=0),
)
# Puestos únicos: un representante nacional por país, un coordinador y un
# vice-coordinador por iniciativa. La base de datos cierra la carrera entre
# dos administradores que guardan a la vez.
sa.Index('initiative_associate_representative_unique', associates.c.group_id, associates.c.country,
         unique=True, postgresql_where=associates.c.role == 'national_representative')
sa.Index('initiative_associate_single_role_unique', associates.c.group_id, associates.c.role,
         unique=True, postgresql_where=associates.c.role.in_(('coordinator', 'vice_coordinator')))
sa.Index('initiative_associate_key_unique', associates.c.group_id, associates.c.key,
         unique=True, postgresql_where=associates.c.key != '')
sa.Index('initiative_associate_user_unique', associates.c.group_id, associates.c.user_id,
         unique=True, postgresql_where=associates.c.user_id != '')

sites = sa.Table(
    'initiative_site', metadata, *_common(),
    sa.Column('kind', sa.UnicodeText, nullable=False, default='site'),
    sa.Column('name', sa.UnicodeText, nullable=False),
    sa.Column('label', sa.UnicodeText, nullable=False, default=''),
    sa.Column('country', sa.UnicodeText, nullable=False, default=''),
    sa.Column('lat', sa.Float, nullable=False),
    sa.Column('lon', sa.Float, nullable=False),
    sa.Column('note', sa.UnicodeText, nullable=False, default=''),
    sa.Column('url', sa.UnicodeText, nullable=False, default=''),
    sa.Column('position', sa.Integer, nullable=False, default=0),
)
sa.Index('initiative_site_key_unique', sites.c.group_id, sites.c.key,
         unique=True, postgresql_where=sites.c.key != '')

activities = sa.Table(
    'initiative_activity', metadata, *_common(),
    # Puntero a ihpix_activity.id; vacío en los registros propios.
    sa.Column('ihpix_activity_id', sa.UnicodeText, nullable=False, default=''),
    sa.Column('activity_type', sa.UnicodeText, nullable=False, default=''),
    sa.Column('title', sa.UnicodeText, nullable=False, default=''),
    sa.Column('when_text', sa.UnicodeText, nullable=False, default=''),
    sa.Column('start_date', sa.UnicodeText, nullable=False, default=''),
    sa.Column('end_date', sa.UnicodeText, nullable=False, default=''),
    sa.Column('where_text', sa.UnicodeText, nullable=False, default=''),
    sa.Column('countries', sa.UnicodeText, nullable=False, default='[]'),
    sa.Column('summary', sa.UnicodeText, nullable=False, default=''),
    sa.Column('url', sa.UnicodeText, nullable=False, default=''),
    sa.Column('source', sa.UnicodeText, nullable=False, default=''),
    sa.Column('public', sa.Boolean, nullable=False, default=True),
    sa.Column('added_by', sa.UnicodeText, nullable=False, default=''),
)
sa.Index('initiative_activity_ihpix_unique', activities.c.group_id, activities.c.ihpix_activity_id,
         unique=True, postgresql_where=activities.c.ihpix_activity_id != '')
sa.Index('initiative_activity_ihpix_lookup', activities.c.ihpix_activity_id)
sa.Index('initiative_activity_key_unique', activities.c.group_id, activities.c.key,
         unique=True, postgresql_where=activities.c.key != '')

TABLES = {'associate': associates, 'site': sites, 'activity': activities}
_ready = False


def init_db():
    """Crea las tablas si faltan. Serializa el DDL entre réplicas."""
    global _ready
    if _ready:
        return
    with model.meta.engine.begin() as conn:
        conn.execute(sa.text('SELECT pg_advisory_xact_lock(19591130)'))
        metadata.create_all(conn)
    _ready = True


def lock_group(group_id):
    """Serializa las escrituras de una iniciativa dentro de la transacción."""
    model.Session.execute(sa.text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'),
                          {'key': 'initiative-hub:' + group_id})


def _dict(table, row):
    out = dict(row)
    for key in ('created_at', 'updated_at'):
        if out.get(key):
            out[key] = out[key].isoformat()
    if table is activities:
        try:
            out['countries'] = json.loads(out.get('countries') or '[]')
        except ValueError:
            out['countries'] = []
    return out


def _values(table, values):
    values = dict(values)
    if table is activities and 'countries' in values:
        values['countries'] = json.dumps(list(values['countries'] or []), ensure_ascii=False)
    return values


def rows(kind, group_id, **where):
    table = TABLES[kind]
    query = sa.select(table).where(table.c.group_id == group_id)
    for column, value in where.items():
        query = query.where(table.c[column] == value)
    order = [table.c.position, table.c.name] if kind != 'activity' else [table.c.created_at]
    result = model.Session.execute(query.order_by(*order)).mappings().all()
    return [_dict(table, r) for r in result]


def get(kind, row_id, group_id=None):
    table = TABLES[kind]
    query = sa.select(table).where(table.c.id == row_id)
    if group_id:
        query = query.where(table.c.group_id == group_id)
    row = model.Session.execute(query).mappings().first()
    return _dict(table, row) if row else None


def by_key(kind, group_id, key):
    table = TABLES[kind]
    row = model.Session.execute(sa.select(table).where(
        table.c.group_id == group_id, table.c.key == key)).mappings().first()
    return _dict(table, row) if row else None


def insert(kind, group_id, values, actor='', key=''):
    table = TABLES[kind]
    now = dt.datetime.utcnow()
    row_id = str(uuid.uuid4())
    model.Session.execute(table.insert().values(
        id=row_id, group_id=group_id, key=key or '', created_at=now, updated_at=now,
        updated_by=actor or '', **_values(table, values)))
    return row_id


def update(kind, row_id, values, actor=''):
    table = TABLES[kind]
    model.Session.execute(table.update().where(table.c.id == row_id).values(
        updated_at=dt.datetime.utcnow(), updated_by=actor or '', **_values(table, values)))


def delete(kind, row_id, group_id):
    table = TABLES[kind]
    result = model.Session.execute(table.delete().where(
        table.c.id == row_id, table.c.group_id == group_id))
    return result.rowcount


def links_for_activity(ihpix_activity_id):
    """Punteros (uno por iniciativa) de una actividad IHP-IX."""
    result = model.Session.execute(sa.select(activities).where(
        activities.c.ihpix_activity_id == ihpix_activity_id)).mappings().all()
    return [_dict(activities, r) for r in result]


def linked_activity_ids(group_id):
    result = model.Session.execute(sa.select(activities.c.ihpix_activity_id).where(
        activities.c.group_id == group_id, activities.c.ihpix_activity_id != '')).fetchall()
    return [r[0] for r in result]


def associate_for_user(group_id, user_id):
    row = model.Session.execute(sa.select(associates).where(
        associates.c.group_id == group_id, associates.c.user_id == user_id)).mappings().first()
    return _dict(associates, row) if row else None
