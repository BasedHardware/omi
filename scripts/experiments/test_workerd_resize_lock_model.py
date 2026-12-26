# LIFECYCLE: permanent
"""Offline protocol model only. No workflow imports this module or talks to a cluster."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

MUTATIONS = ('install', 'migration', 'rollback', 'resize')
TTL = 30  # Synthetic clock ticks, not production policy.


class Stand(unittest.TestCase):
    """Each caller opens its own connection. SQL transactions model the single admission authority."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = Path(root.name) / 'stand.db'
        self.now = 0
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE gate (epoch INTEGER, owner TEXT, kind TEXT, expires INTEGER, urgent TEXT);
                INSERT INTO gate VALUES (0, NULL, NULL, NULL, NULL);
                CREATE TABLE resize_hold (failed_epoch INTEGER PRIMARY KEY, target TEXT);
                CREATE TABLE intent (epoch INTEGER PRIMARY KEY, operation TEXT UNIQUE);
            """)
        # Fake service lives independently of the caller. Missing evidence is never terminal.
        self.server = {}

    def update(self, statement, **args):
        with closing(sqlite3.connect(self.db)) as db, db:
            return db.execute(statement, dict(args, now=self.now, end=self.now + TTL)).fetchone()

    def claim(self, owner, kind):
        if kind not in MUTATIONS:
            raise ValueError(kind)
        row = self.update(
            """UPDATE gate SET epoch=epoch+1, owner=:owner, kind=:kind, expires=:end, urgent=NULL
               WHERE (owner IS NULL OR expires<=:now)
                 AND NOT EXISTS (SELECT 1 FROM intent)
                 AND (:kind!='resize' OR NOT EXISTS (SELECT 1 FROM resize_hold))
                 AND (urgent IS NULL OR (urgent=:owner AND :kind='rollback'))
               RETURNING epoch""",
            owner=owner,
            kind=kind,
        )
        return (owner, row[0]) if row else None

    def renew(self, lease):
        return self.update(
            """UPDATE gate SET expires=:end WHERE owner=:owner AND epoch=:epoch AND expires>:now
               AND (urgent IS NULL OR EXISTS (SELECT 1 FROM intent)) RETURNING expires""",
            owner=lease[0],
            epoch=lease[1],
        )

    def dispatch(self, lease, op):
        # Commit the intent before sending. The only simulated sender is the admission authority.
        return self.update(
            """INSERT INTO intent SELECT epoch,:op FROM gate
               WHERE owner=:owner AND epoch=:epoch AND expires>:now AND urgent IS NULL
                 AND NOT EXISTS (SELECT 1 FROM intent) RETURNING operation""",
            op=op,
            owner=lease[0],
            epoch=lease[1],
        )

    def emergency(self, request):
        # Represents an already approved incident request, not user-supplied priority.
        return self.update('UPDATE gate SET urgent=:id WHERE urgent IS NULL RETURNING urgent', id=request)

    def cancel_reservation(self, request, *, commander, operator):
        # Both approval flags represent independently verified evidence in this fixture.
        if not (commander and operator):
            return None
        return self.update('UPDATE gate SET urgent=NULL WHERE urgent=:id RETURNING epoch', id=request)

    def reconcile(self, epoch, op):
        observed = self.server.get(op)
        partial = observed == (epoch, 'failed-stable', ('024', '025'), 'privacy-unconfirmed', 'old', 'candidate')
        if not partial and observed != (epoch, 'terminal-and-verified'):
            return False
        with closing(sqlite3.connect(self.db)) as db, db:
            if db.execute('DELETE FROM intent WHERE epoch=? AND operation=?', (epoch, op)).rowcount != 1:
                return False
            if partial:
                db.execute('INSERT INTO resize_hold VALUES (?, ?)', (epoch, observed[-1]))
            db.execute('UPDATE gate SET owner=NULL, kind=NULL, expires=NULL WHERE epoch=?', (epoch,))
            return True

    def resolve_resize_hold(self, epoch):
        # Independent readback, including a completed recovery, bound to the failed generation.
        proof = self.server.get(('recovery', epoch))
        if proof != (('024', '025'), 'privacy-ok', 'installed', 'candidate', 'healthy', 'quiet'):
            return None
        return self.update(
            """DELETE FROM resize_hold WHERE failed_epoch=:epoch AND target=:digest
               AND NOT EXISTS (SELECT 1 FROM intent)
               AND NOT EXISTS (SELECT 1 FROM gate WHERE owner IS NOT NULL OR urgent IS NOT NULL)
               RETURNING failed_epoch""",
            epoch=epoch,
            digest=proof[3],
        )

    def test_partial_failure_with_uninstalled_image(self):
        lease = self.claim('release', 'migration')
        epoch = lease[1]
        self.assertTrue(self.dispatch(lease, 'schema'))
        self.server['schema'] = (epoch, 'failed', ('024', '025'))
        self.assertFalse(self.reconcile(epoch, 'schema'))
        self.now += TTL + 1
        self.assertIsNone(self.claim('ops', 'resize'))
        self.server['schema'] = (epoch, 'failed-stable', ('024', '025'), 'privacy-unconfirmed', 'old', 'candidate')
        self.assertTrue(self.reconcile(epoch, 'schema'))
        self.assertIsNone(self.claim('ops', 'resize'))
        key = ('recovery', epoch)
        complete = (('024', '025'), 'privacy-ok', 'installed', 'candidate', 'healthy', 'quiet')
        for index, bad in enumerate([('024',), 'missing', 'built', 'old', 'warming', 'pending']):
            self.server[key] = (*complete[:index], bad, *complete[index + 1 :])
            self.assertIsNone(self.resolve_resize_hold(epoch))
            self.assertIsNone(self.claim('ops', 'resize'))
        recovery = self.claim('release', 'install')
        self.assertTrue(self.dispatch(recovery, 'fix'))
        self.server[key] = complete
        self.assertIsNone(self.resolve_resize_hold(epoch))
        self.server['fix'] = (recovery[1], 'terminal-and-verified')
        self.assertTrue(self.reconcile(recovery[1], 'fix'))
        self.assertIsNone(self.resolve_resize_hold(recovery[1]))
        self.assertTrue(self.resolve_resize_hold(epoch))
        self.assertTrue(self.claim('ops', 'resize'))

    def test_cancel_only_matching_unclaimed_reservation(self):
        self.emergency('incident')
        self.assertIsNone(self.cancel_reservation('other', commander=True, operator=True))
        self.assertIsNone(self.cancel_reservation('incident', commander=True, operator=False))
        self.assertIsNone(self.claim('ops', 'resize'))
        self.assertTrue(self.cancel_reservation('incident', commander=True, operator=True))
        self.emergency('next')
        self.assertTrue(self.claim('next', 'rollback'))
        self.assertIsNone(self.cancel_reservation('next', commander=True, operator=True))
        self.assertIsNone(self.claim('ops', 'resize'))

    def test_both_orders_and_disconnect(self):
        for kind in MUTATIONS[:-1]:
            for first, second in [(kind, 'resize'), ('resize', kind)]:
                with self.subTest(first=first, second=second):
                    lease = self.claim('a', first)
                    op = str(lease[1])
                    self.assertTrue(self.dispatch(lease, op))
                    self.assertIsNone(self.claim('b', second))
                    self.now += TTL + 1
                    # A new connection must see the intent after a lost acknowledgement.
                    for state in ('unknown', 'running', 'finished-before-readiness'):
                        self.server[op] = (lease[1], state)
                        self.assertFalse(self.reconcile(lease[1], op))
                        self.assertIsNone(self.claim('b', second))
                    self.server[op] = (lease[1], 'terminal-and-verified')
                    self.assertTrue(self.reconcile(lease[1], op))
                    self.assertTrue(self.claim('b', second))
                    self.assertFalse(self.reconcile(lease[1], op))
                    self.now += TTL

    def test_expiry_and_stale_sender(self):
        old = self.claim('a', 'install')
        self.now += TTL - 1
        self.assertTrue(self.renew(old))
        self.now += 1
        self.assertIsNone(self.claim('b', 'resize'))
        self.now += TTL - 1
        self.assertIsNone(self.renew(old))
        self.assertIsNone(self.dispatch(old, 'late'))
        new = self.claim('a', 'resize')
        self.assertNotEqual(old, new)
        self.assertIsNone(self.dispatch(old, 'late'))
        self.assertTrue(self.dispatch(new, 'real'))
        self.assertIsNone(self.dispatch(new, 'duplicate'))
        self.server['real'] = (old[1], 'terminal-and-verified')
        self.assertFalse(self.reconcile(new[1], 'real'))
        self.assertIsNone(self.claim('b', 'migration'))

    def test_urgent_rollback_goes_next(self):
        lease = self.claim('a', 'resize')
        self.dispatch(lease, 'change')
        self.assertTrue(self.emergency('incident'))
        self.assertIsNone(self.emergency('other'))
        self.now += 10 * TTL
        self.assertIsNone(self.claim('incident', 'rollback'))
        self.server['change'] = (lease[1], 'terminal-and-verified')
        self.assertTrue(self.reconcile(lease[1], 'change'))
        self.assertIsNone(self.claim('ordinary', 'install'))
        self.assertIsNone(self.claim('incident', 'migration'))
        self.assertTrue(self.claim('incident', 'rollback'))

    def test_priority_prevents_new_send(self):
        lease = self.claim('a', 'migration')
        self.emergency('incident')
        self.assertIsNone(self.dispatch(lease, 'blocked'))
        self.assertIsNone(self.renew(lease))
        self.now += TTL
        self.assertTrue(self.claim('incident', 'rollback'))

    def test_simultaneous_start(self):
        barrier = Barrier(2)

        def race(kind):
            barrier.wait(timeout=5)
            return self.claim(kind, kind)

        with ThreadPoolExecutor(2) as pool:
            leases = list(pool.map(race, ['install', 'resize']))
        self.assertEqual(sum(bool(x) for x in leases), 1)

    def test_build_is_outside_the_gate(self):
        with self.assertRaises(ValueError):
            self.claim('build', 'image-only')
        self.assertEqual(self.claim('a', 'install'), ('a', 1))


if __name__ == '__main__':
    unittest.main()
