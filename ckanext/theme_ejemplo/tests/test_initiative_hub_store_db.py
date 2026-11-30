"""Tablas del formato nuevo de página de iniciativa, contra PostgreSQL real.

Requiere una base aislada de CKAN (la misma variable que
test_initiative_membership_db.py). Cubre lo que solo la base de datos puede
garantizar: los puestos únicos de la nómina y que la carga repetible no duplica.
"""
import os
import unittest
import uuid

if not os.environ.get('INITIATIVE_TEST_DATABASE_URL'):
    raise unittest.SkipTest('Requires isolated PostgreSQL and CKAN runtime')

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
import ckan.model as model
from ckanext.theme_ejemplo import initiative_hub as hub
from ckanext.theme_ejemplo import initiative_hub_rules as R
from ckanext.theme_ejemplo import initiative_hub_store as S


class InitiativeHubStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model.init_model(sa.create_engine(os.environ['INITIATIVE_TEST_DATABASE_URL']))
        S.init_db()
        S.init_db()  # idempotente

    def setUp(self):
        model.Session.rollback()
        self.gid = 'hub-test-' + uuid.uuid4().hex[:12]
        self.other = self.gid + '-other'

    def tearDown(self):
        model.Session.rollback()
        for table in S.TABLES.values():
            model.Session.execute(table.delete().where(table.c.group_id.in_([self.gid, self.other])))
        model.Session.commit()
        model.Session.remove()

    def person(self, **kw):
        data = {'name': 'Ana', 'role': 'member', 'country': '', 'organization': ''}
        data.update(kw)
        return R.clean_associate(data)

    def test_one_national_representative_per_country(self):
        S.insert('associate', self.gid, self.person(role='national_representative', country='chile', name='A'))
        S.insert('associate', self.gid, self.person(role='national_representative', country='peru', name='B'))
        S.insert('associate', self.other, self.person(role='national_representative', country='chile', name='C'))
        model.Session.commit()
        with self.assertRaises(IntegrityError):
            S.insert('associate', self.gid, self.person(role='national_representative', country='chile', name='D'))
            model.Session.commit()
        model.Session.rollback()
        self.assertEqual(len(S.rows('associate', self.gid)), 2)

    def test_one_coordinator_and_one_vice_coordinator(self):
        S.insert('associate', self.gid, self.person(role='coordinator', name='A'))
        S.insert('associate', self.gid, self.person(role='vice_coordinator', name='B'))
        S.insert('associate', self.gid, self.person(role='member', name='C'))
        S.insert('associate', self.gid, self.person(role='member', name='D'))
        model.Session.commit()
        with self.assertRaises(IntegrityError):
            S.insert('associate', self.gid, self.person(role='coordinator', name='E'))
            model.Session.commit()
        model.Session.rollback()

    def test_one_roster_row_per_account(self):
        S.insert('associate', self.gid, self.person(name='A', user_id='u1'))
        S.insert('associate', self.gid, self.person(name='No account'))
        S.insert('associate', self.gid, self.person(name='No account either'))
        model.Session.commit()
        self.assertEqual(S.associate_for_user(self.gid, 'u1')['name'], 'A')
        with self.assertRaises(IntegrityError):
            S.insert('associate', self.gid, self.person(name='A again', user_id='u1'))
            model.Session.commit()
        model.Session.rollback()

    def test_repeating_a_load_updates_instead_of_duplicating(self):
        site = R.clean_site({'name': 'Zongo Glacier', 'lat': -16.27, 'lon': -68.17, 'country': 'bolivia'})
        self.assertEqual(hub._upsert('site', self.gid, 'site-zongo', site, 'loader'), 'created')
        model.Session.commit()
        changed = dict(site, note='GLACIOCLIM observatory site')
        self.assertEqual(hub._upsert('site', self.gid, 'site-zongo', changed, 'loader'), 'updated')
        model.Session.commit()
        rows = S.rows('site', self.gid)
        self.assertEqual([(r['key'], r['note'], r['updated_by']) for r in rows],
                         [('site-zongo', 'GLACIOCLIM observatory site', 'loader')])
        # Las filas creadas a mano (sin clave) conviven con las de la carga
        S.insert('site', self.gid, R.clean_site({'name': 'Manual', 'lat': 1, 'lon': 2}))
        S.insert('site', self.gid, R.clean_site({'name': 'Manual 2', 'lat': 1, 'lon': 2}))
        model.Session.commit()
        self.assertEqual(len(S.rows('site', self.gid)), 3)

    def test_an_ihpix_activity_is_linked_once_per_initiative(self):
        S.insert('activity', self.gid, {'ihpix_activity_id': 'act-1', 'public': True, 'added_by': 'u1'})
        S.insert('activity', self.other, {'ihpix_activity_id': 'act-1', 'public': False, 'added_by': 'u2'})
        own = R.clean_activity({'title': 'Founding meeting', 'activity_type': 'meeting', 'when_text': 'March 2003',
                                'countries': ['chile', 'peru']})
        S.insert('activity', self.gid, own)
        S.insert('activity', self.gid, dict(own, title='Another record'))
        model.Session.commit()
        self.assertEqual(S.linked_activity_ids(self.gid), ['act-1'])
        self.assertEqual({(l['group_id'], l['public']) for l in S.links_for_activity('act-1')},
                         {(self.gid, True), (self.other, False)})
        records = [r for r in S.rows('activity', self.gid) if not r['ihpix_activity_id']]
        self.assertEqual(records[0]['countries'], ['chile', 'peru'])
        with self.assertRaises(IntegrityError):
            S.insert('activity', self.gid, {'ihpix_activity_id': 'act-1', 'public': True})
            model.Session.commit()
        model.Session.rollback()

    def test_delete_only_touches_the_given_initiative(self):
        row = S.insert('site', self.gid, R.clean_site({'name': 'X', 'lat': 0, 'lon': 0}))
        model.Session.commit()
        self.assertEqual(S.delete('site', row, self.other), 0)
        self.assertEqual(S.delete('site', row, self.gid), 1)
        model.Session.commit()
        self.assertIsNone(S.get('site', row))


if __name__ == '__main__':
    unittest.main()
