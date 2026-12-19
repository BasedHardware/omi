from copy import deepcopy
import unittest

from scripts.listen_canary_routes import (
    BACKEND_ROOT,
    DISPLAY_PATHS,
    HOST,
    INCUMBENT,
    PATHS,
    RULE_PATHS,
    SECOND_SLOT,
    URL_MAP,
    active_backend,
    plan,
)
from scripts.listen_canary_cloud import RELEASES, select_release
from scripts.listen_canary_rollout import RolloutError


def snapshot() -> dict:
    return {
        'name': URL_MAP,
        'fingerprint': 'dispatch-snapshot',
        'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [
            {
                'name': 'api',
                'pathRules': [
                    {'paths': sorted(RULE_PATHS), 'service': INCUMBENT},
                    {'paths': ['/other'], 'service': 'other'},
                ],
            },
            {'name': 'unrelated', 'defaultService': 'web'},
        ],
    }


class TestListenCanaryRoutes(unittest.TestCase):
    def test_live_rule_carries_the_declared_display_path_with_capture(self):
        # Production's map routes display-only live words to the same backend
        # in the capture rule (2026-12-04 patch); the stage plan moves both.
        self.assertEqual(DISPLAY_PATHS, frozenset(('/v4/live-words',)))
        self.assertEqual(RULE_PATHS, PATHS | DISPLAY_PATHS)
        live = snapshot()
        self.assertEqual(active_backend(live), INCUMBENT)
        patch = plan(live, INCUMBENT, 0, 10)
        paths = patch['pathMatchers'][0]['pathRules'][0]['paths']
        self.assertEqual(frozenset(paths), RULE_PATHS)

    def test_kill_switch_targets_the_active_release_without_changing_the_route(self):
        for active, inactive in ((INCUMBENT, SECOND_SLOT), (SECOND_SLOT, INCUMBENT)):
            live = snapshot()
            live['pathMatchers'][0]['pathRules'][0]['service'] = active
            original = deepcopy(live)
            self.assertEqual(select_release('deploy', '', live), RELEASES[active])
            self.assertEqual(select_release('rollback', '', live), RELEASES[active])
            self.assertEqual(select_release('weighted', 'true', live), RELEASES[inactive])
            self.assertEqual(live, original)
            with self.assertRaisesRegex(RolloutError, 'disabled'):
                select_release('weighted', '', live)

    def test_full_roll_refuses_a_split_route(self):
        live = snapshot()
        live.update(plan(live, INCUMBENT, 0, 10))
        with self.assertRaisesRegex(RolloutError, 'split'):
            select_release('deploy', '', live)

    def test_plan_preserves_unrelated_paths_and_fences_write_with_fingerprint(self):
        before = snapshot()
        original = deepcopy(before)
        patch = plan(before, INCUMBENT, 0, 10)
        self.assertEqual(before, original)
        self.assertEqual(patch['fingerprint'], before['fingerprint'])
        self.assertEqual(patch['pathMatchers'][1], before['pathMatchers'][1])
        self.assertEqual(patch['pathMatchers'][0]['pathRules'][1], before['pathMatchers'][0]['pathRules'][1])
        listen = patch['pathMatchers'][0]['pathRules'][0]
        self.assertEqual(
            listen['routeAction']['weightedBackendServices'],
            [
                {'backendService': INCUMBENT, 'weight': 90},
                {'backendService': SECOND_SLOT, 'weight': 10},
            ],
        )

    def test_plan_can_promote_to_b_and_use_b_as_the_next_incumbent(self):
        live = snapshot()
        for old, new in ((0, 10), (10, 100)):
            live.update(plan(live, INCUMBENT, old, new))
        self.assertEqual(live['pathMatchers'][0]['pathRules'][0]['service'], SECOND_SLOT)
        live.update(plan(live, SECOND_SLOT, 0, 10))
        live.update(plan(live, SECOND_SLOT, 10, 0))
        self.assertEqual(live['pathMatchers'][0]['pathRules'][0]['service'], SECOND_SLOT)

    def test_plan_refuses_a_separate_display_rule_without_changing_the_snapshot(self):
        live = snapshot()
        live['pathMatchers'][0]['pathRules'][0]['paths'] = sorted(PATHS)
        live['pathMatchers'][0]['pathRules'].append({'paths': sorted(DISPLAY_PATHS), 'service': INCUMBENT})
        original = deepcopy(live)
        with self.assertRaisesRegex(ValueError, 'separate Listen display route'):
            plan(live, INCUMBENT, 0, 10)
        self.assertEqual(live, original)

    def test_plan_refuses_drift_and_skipped_stages(self):
        live = snapshot()
        with self.assertRaisesRegex(ValueError, 'one stage'):
            plan(live, INCUMBENT, 0, 100)
        with self.assertRaisesRegex(ValueError, 'outside the reviewed stage plan'):
            plan(live, INCUMBENT, 10, 25)
        with self.assertRaisesRegex(ValueError, 'differs'):
            plan(live, INCUMBENT, 10, 100)
        live['pathMatchers'][0]['pathRules'][0]['paths'].append('/other')
        with self.assertRaisesRegex(ValueError, 'declared Listen paths'):
            plan(live, INCUMBENT, 0, 10)

    def test_active_backend_only_excludes_listend_when_explicitly_allowed(self):
        listend = BACKEND_ROOT + 'custom-domains-api-omi-me-listend-49a4-be'
        for slot in (INCUMBENT, SECOND_SLOT):
            live = {
                'name': URL_MAP,
                'fingerprint': 'route-rules-live',
                'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
                'pathMatchers': [
                    {
                        'name': 'api',
                        'routeRules': [
                            {
                                'priority': idx,
                                'matchRules': [{'fullPathMatch': path}],
                                'service': listend if path == '/v4/listen' else slot,
                            }
                            for idx, path in enumerate(sorted(RULE_PATHS), start=10)
                        ],
                    }
                ],
            }
            with self.assertRaisesRegex(ValueError, 'not routed alike'):
                active_backend(live)
            self.assertEqual(active_backend(live, allow_listend=True), slot)

        # A mismatch on another Listen path still fails closed even with allow_listend=True.
        drifted = {
            'name': URL_MAP,
            'fingerprint': 'route-rules-drifted',
            'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
            'pathMatchers': [
                {
                    'name': 'api',
                    'routeRules': [
                        {
                            'priority': idx,
                            'matchRules': [{'fullPathMatch': path}],
                            'service': (
                                listend
                                if path == '/v4/listen'
                                else (SECOND_SLOT if path == '/v3/listen' else INCUMBENT)
                            ),
                        }
                        for idx, path in enumerate(sorted(RULE_PATHS), start=10)
                    ],
                }
            ],
        }
        with self.assertRaisesRegex(ValueError, 'not routed alike'):
            active_backend(drifted, allow_listend=True)
