"""Run from this directory: python3 -m unittest test_burndown -v"""

import re
import tempfile
from datetime import datetime
import unittest
from pathlib import Path

import burndown
import traffic_query

PYTHON = [
    {'method': m, 'path': p}
    for m, p in [
        ('GET', '/health'),
        ('GET', '/v2/desktop/update-policy'),
        ('GET', '/v2/firmware/latest'),
        ('GET', '/v1/conversations/live'),
        ('GET', '/v1/conversations/{conversation_id}'),
        ('GET', '/v1/conversations'),
        ('POST', '/v1/jit/trigger-feedback'),
        ('GET', '/v1/users/profile-lite'),
        ('GET', '/v1/action-items'),
        ('PATCH', '/v1/action-items/{action_item_id}'),
        ('POST', '/v1/conversations-v3/reconcile'),
        ('DELETE', '/v1/conversations-v3/reconcile'),
        ('GET', '/v1/apps'),
        ('GET', '/v1/task-integrations/default'),
        ('PUT', '/v1/task-integrations/default'),
        ('POST', '/v1/conversations/task-presence'),
        ('POST', '/v1/conversations/from-segments'),
    ]
]
APID_ALL = [
    {'unit': u, 'method': m, 'path': p, 'effect': e, 'auth_activity': a, 'mountable_in_mode': True}
    for u, m, p, e, a in [
        ('updates', 'GET', '/v2/desktop/update-policy', 'pure_read', 'read_only'),
        ('updates', 'GET', '/v2/firmware/latest', 'pure_read', 'read_only'),
        ('conversations', 'GET', '/v1/conversations', 'pure_read', 'read_only'),
        ('conversations', 'GET', '/v1/conversations/{conversation_id}', 'pure_read', 'read_only'),
        ('edge', 'POST', '/v1/jit/trigger-feedback', 'pure_read', 'read_only'),
        ('users', 'GET', '/v1/users/profile-lite', 'pure_read', 'read_only'),
        ('appscatalog', 'GET', '/v1/apps', 'pure_read', 'read_only'),
        ('action-items', 'GET', '/v1/action-items', 'read_with_cache', 'with_activity_hooks'),
        ('action-items', 'PATCH', '/v1/action-items/{id}', 'mutation', 'read_only'),
    ]
]
APID_RO = [dict(r, mountable_in_mode=r['effect'] != 'mutation' and r['auth_activity'] == 'read_only') for r in APID_ALL]
WAVES = {
    'waves': [
        {
            'name': '2A',
            'routes': [
                {'unit': 'updates', 'method': 'GET', 'pattern': '/v2/firmware/latest'},
                {'unit': 'appscatalog', 'method': 'GET', 'pattern': '/v1/apps'},
            ],
        }
    ]
}
DECIDED = {
    'routes': [
        {'method': 'GET', 'path': '/v2/desktop/update-policy', 'unit': 'updates', 'status': 'serving'},
        {
            'method': 'GET',
            'path': '/v1/conversations',
            'unit': 'conversations',
            'status': 'in wave SCA-9191',
            'slice': 0.75,
            'note': 'poll',
            'rest': {'status': 'ported, not at parity', 'note': 'no cursor'},
        },
        {
            'method': 'POST',
            'path': '/v1/conversations/task-presence',
            'unit': 'pipelinehttp',
            'status': 'in wave SCA-9190',
        },
        {'unit': 'appscatalog', 'status': 'ported, not at parity', 'note': 'refuses incumbent env'},
    ],
    'never_paths': ['/health'],
}
TRAFFIC = [
    {'service': s, 'method': m, 'template': t, 'requests': n, 'request_seconds': sec}
    for s, m, t, n, sec in [
        ('backend', 'GET', '/v1/conversations', 400, 40.0),
        ('backend', 'GET', '/v1/conversations/{id}', 100, 10.0),
        ('backend', 'GET', '/v1/conversations/live', 50, 5.0),
        ('backend-sync', 'POST', '/v1/{id}/reconcile', 200, 400.0),
        ('backend', 'OPTIONS', '/v1/conversations', 30, 0.0),
        ('backend', 'GET', '/favicon.ico', 20, 0.0),
        ('backend', 'GET', '(unmatched classes under 50)', 10, 1.0),
    ]
]


def go_tree(root: Path) -> Path:
    """A backend-go stand-in: `wired` is imported by cmd/apid, `pipe` (built as prefix + tail) is not."""
    for rel, text in {
        'cmd/apid/main.go': 'import "github.com/BasedHardware/omi/backend-go/internal/api/wired"\n',
        'internal/api/wired/unit.go': 'var p = "/v1/conversations/from-segments"\n',
        'internal/api/pipe/unit.go': 'const v3 = "/v1/conversations-v3/"\nvar a = route("POST", v3 + "reconcile")\n',
        # Like taskintegrations: GET is declared with /default, PUT only with another path.
        'internal/api/ti/unit.go': '{Method: "GET", Pattern: "/v1/task-integrations/default"},\n'
        '{Method: "PUT", Pattern: "/v1/task-integrations/other"},\n',
        'internal/api/pipe/unit_test.go': 'var t = "/v1/conversations/from-segments"\n',
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


class BurndownTest(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            literals = burndown.unwired_literals(go_tree(Path(tmp)))
        self.status = burndown.classify(PYTHON, APID_ALL, APID_RO, WAVES, DECIDED, literals)

    def st(self, method, path):
        return self.status[(method, burndown.norm(path))][0]

    def test_each_status_rule(self):
        self.assertEqual(self.st('GET', '/health'), 'never')
        self.assertEqual(self.st('GET', '/v2/desktop/update-policy'), 'serving')
        self.assertEqual(self.st('GET', '/v2/firmware/latest'), 'in wave 2A')
        self.assertEqual(self.st('POST', '/v1/jit/trigger-feedback'), 'in wave 2D')
        self.assertEqual(self.st('GET', '/v1/users/profile-lite'), 'ported, wave-ready')
        self.assertEqual(self.st('GET', '/v1/action-items'), 'ported, not wired')
        self.assertEqual(self.st('PATCH', '/v1/action-items/{action_item_id}'), 'ported, not at parity')
        self.assertEqual(self.st('POST', '/v1/conversations-v3/reconcile'), 'ported, not wired')
        self.assertEqual(self.status[('POST', '/v1/conversations-v3/reconcile')][1], 'pipe')
        # A method the unwired package never names is not ported, even when the path matches.
        self.assertEqual(self.st('DELETE', '/v1/conversations-v3/reconcile'), 'not ported')
        # Method and path are matched as declared together: the PUT is not ported (F2).
        self.assertEqual(self.st('GET', '/v1/task-integrations/default'), 'ported, not wired')
        self.assertEqual(self.st('PUT', '/v1/task-integrations/default'), 'not ported')
        # A whole-unit decision outranks a wave entry.
        self.assertEqual(self.st('GET', '/v1/apps'), 'ported, not at parity')
        self.assertEqual(self.st('POST', '/v1/conversations/task-presence'), 'in wave SCA-9190')
        # Wired package literals and test files never count as "not wired".
        self.assertEqual(self.st('POST', '/v1/conversations/from-segments'), 'not ported')
        self.assertEqual(self.st('GET', '/v1/conversations/live'), 'not ported')

    def test_join_traffic(self):
        rows = {
            (r['service'], r['method'], r['path'], r['status']): r for r in burndown.join(PYTHON, self.status, TRAFFIC)
        }
        # Route order: the literal `live` wins over the template; a collapsed id goes to the template.
        self.assertEqual(rows[('backend', 'GET', '/v1/conversations/live', 'not ported')]['requests'], 50)
        self.assertEqual(
            rows[('backend', 'GET', '/v1/conversations/{conversation_id}', 'ported, wave-ready')]['requests'], 100
        )
        # A slice splits one route's traffic between two statuses.
        self.assertEqual(rows[('backend', 'GET', '/v1/conversations', 'in wave SCA-9191')]['requests'], 300)
        self.assertEqual(rows[('backend', 'GET', '/v1/conversations', 'ported, not at parity')]['requests'], 100)
        # A literal segment the collapse turned into {id} still finds its route.
        self.assertEqual(
            rows[('backend-sync', 'POST', '/v1/conversations-v3/reconcile', 'ported, not wired')]['seconds'], 400.0
        )
        self.assertEqual(rows[('backend', 'OPTIONS', '/v1/conversations', 'never')]['note'], 'CORS preflight')
        self.assertEqual(rows[('backend', 'GET', '/favicon.ico', 'not ported')]['note'], '(no Python route)')
        self.assertEqual(
            rows[('backend', 'GET', '(unmatched classes under 50)', 'not ported')]['note'],
            'unattributed: unmatched classes under 50',
        )
        # A route without traffic still has its row.
        self.assertEqual(rows[('-', 'GET', '/v1/users/profile-lite', 'ported, wave-ready')]['requests'], 0)
        self.assertEqual(sum(r['requests'] for r in rows.values()), sum(t['requests'] for t in TRAFFIC))

    def test_totals(self):
        out = burndown.render(burndown.join(PYTHON, self.status, TRAFFIC))
        self.assertIn('| in wave SCA-9191 | 1 | 300 | 37.04% | 30 | 6.58% |', out)
        self.assertIn('| **total** |', out)


class TrafficQueryTest(unittest.TestCase):
    """F3: a matched route keeps its count however small; only unmatched classes under 50 fold."""

    def readout(self, classes):
        """traffic_query.py's selection, in Python: first strict match, then relaxed, else the floor."""
        pats = [(r['method'], r['path']) + tuple(map(re.compile, traffic_query.regexes(r['path']))) for r in PYTHON]
        out = []
        for service, method, template, n in classes:
            route = next((p for m, p, s, _ in pats if m == method and s.match(template)), None) or next(
                (p for m, p, _, x in pats if m == method and x.match(template)), None
            )
            if route is None and n < 50:
                route = '(unmatched classes under 50)'
            out.append(
                {
                    'service': service,
                    'method': method,
                    'template': route or template,
                    'requests': n,
                    'request_seconds': float(n),
                }
            )
        return out

    def test_low_volume_route_keeps_its_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = burndown.classify(
                PYTHON, APID_ALL, APID_RO, WAVES, DECIDED, burndown.unwired_literals(go_tree(Path(tmp)))
            )
        traffic = self.readout(
            [
                ('backend', 'GET', '/v1/users/profile-lite', 7),  # 1-49 requests: the old query folded it to 0
                ('backend-sync', 'POST', '/v1/{id}/reconcile', 3),  # the collapse hid `conversations-v3`
                ('backend', 'GET', '/v9/unknown/thing', 3),  # unmatched, under 50: folds
            ]
        )
        rows = {(r['path'], r['status']): r for r in burndown.join(PYTHON, status, traffic)}
        self.assertEqual(rows[('/v1/users/profile-lite', 'ported, wave-ready')]['requests'], 7)
        self.assertEqual(rows[('/v1/conversations-v3/reconcile', 'ported, not wired')]['requests'], 3)
        self.assertEqual(rows[('(unmatched classes under 50)', 'not ported')]['requests'], 3)
        self.assertNotIn(('/v9/unknown/thing', 'not ported'), rows)

    def test_query_has_no_floor_on_matched_routes(self):
        sql = traffic_query.query(PYTHON, datetime(2026, 12, 15, 3, 51, 17))
        self.assertNotIn('HAVING', sql)
        self.assertIn(
            "COALESCE(s.route, x.route, IF(g.requests >= 50, g.template, '(unmatched classes under 50)'))", sql
        )
        self.assertIn("TIMESTAMP('2026-12-14T03:51:17Z')", sql)
        self.assertIn("'20261214', '20261215'", sql)


if __name__ == '__main__':
    unittest.main()
