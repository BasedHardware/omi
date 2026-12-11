from copy import deepcopy
import unittest

from scripts.receipts_wait_route import HOST, INCUMBENT, PATH, TARGET, URL_MAP, current_share, plan

SYNC = 'custom-domains-api-omi-me-backend-sync-49a4-be'


def snapshot() -> dict:
    return {
        'name': URL_MAP,
        'fingerprint': 'live-fingerprint',
        'hostRules': [{'hosts': ['web.omi.me'], 'pathMatcher': 'web'}, {'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [
            {'name': 'web', 'defaultService': 'web-be'},
            {
                'name': 'api',
                'defaultService': INCUMBENT,
                'pathRules': [
                    {'paths': ['/*'], 'service': INCUMBENT},
                    {'paths': ['/v2/sync-local-files'], 'service': SYNC},
                ],
            },
        ],
    }


def apply(live: dict, patch: dict) -> dict:
    return {**live, **patch}


class TestReceiptsWaitRoute(unittest.TestCase):
    def test_canary_adds_one_weighted_rule_and_keeps_everything_else(self):
        live = snapshot()
        original = deepcopy(live)
        patch = plan(live, 0, 10)
        self.assertEqual(live, original)
        self.assertEqual(patch['fingerprint'], 'live-fingerprint')
        self.assertEqual(patch['pathMatchers'][0], original['pathMatchers'][0])
        rules = patch['pathMatchers'][1]['pathRules']
        self.assertEqual(rules[:2], original['pathMatchers'][1]['pathRules'])
        self.assertEqual(
            rules[2],
            {
                'paths': [PATH],
                'routeAction': {
                    'weightedBackendServices': [
                        {'backendService': INCUMBENT, 'weight': 90},
                        {'backendService': TARGET, 'weight': 10},
                    ]
                },
            },
        )

    def test_full_walk_and_rollback_restore_the_original_matchers(self):
        live = snapshot()
        live = apply(live, plan(live, 0, 10))
        self.assertEqual(current_share(live), 10)
        live = apply(live, plan(live, 10, 100))
        self.assertEqual(current_share(live), 100)
        self.assertEqual(live['pathMatchers'][1]['pathRules'][2], {'paths': [PATH], 'service': TARGET})
        live = apply(live, plan(live, 100, 0))
        self.assertEqual(live['pathMatchers'], snapshot()['pathMatchers'])

    def test_refuses_skipping_the_canary(self):
        with self.assertRaisesRegex(ValueError, 'advance one stage'):
            plan(snapshot(), 0, 100)

    def test_refuses_a_stale_expected_stage(self):
        live = apply(snapshot(), plan(snapshot(), 0, 10))
        with self.assertRaisesRegex(ValueError, 'differs from the expected stage'):
            plan(live, 0, 10)

    def test_refuses_an_unreviewed_live_rule(self):
        live = snapshot()
        live['pathMatchers'][1]['pathRules'].append({'paths': [PATH], 'service': SYNC})
        with self.assertRaisesRegex(ValueError, 'differs from every reviewed stage'):
            current_share(live)

    def test_refuses_when_waits_do_not_reach_the_incumbent(self):
        live = snapshot()
        live['pathMatchers'][1]['pathRules'][0]['service'] = SYNC
        with self.assertRaisesRegex(ValueError, 'backend incumbent'):
            plan(live, 0, 10)


if __name__ == '__main__':
    unittest.main()
