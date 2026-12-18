"""Fixtures for scripts/check_llm_timeout_classification.py (SCA-7418 class)."""

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import check_llm_timeout_classification as check  # noqa: E402

# The pre-fix tree of 33f10801201 (SCA-7418): external_structure is called while a user
# waits, but model_config never declared it, so it ran on the 15s background deadline.
PRE_FIX_MODEL_CONFIG = """
_FOREGROUND_TIMEOUT_FEATURES = frozenset({'conv_structure', 'memory_l1'})
_BACKGROUND_TIMEOUT_FEATURES = frozenset({'memories'})
"""
EXTERNAL_INTEGRATIONS = """
from utils.llm.clients import get_llm

def get_message_structure(text):
    return get_llm('external_structure').invoke(text)
"""
OTHER_CALLERS = """
from utils.llm import clients
from utils.llm.clients import get_llm as resolve

clients.get_llm('conv_structure')
resolve(feature='memory_l1')
clients.get_llm('memories')
"""


def _tree(files: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp())
    for path, body in files.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(textwrap.dedent(body), encoding='utf-8')
    return root


def _base(model_config: str = PRE_FIX_MODEL_CONFIG) -> dict[str, str]:
    return {
        'backend/utils/llm/model_config.py': model_config,
        'backend/utils/llm/external_integrations.py': EXTERNAL_INTEGRATIONS,
        'backend/routers/other.py': OTHER_CALLERS,
    }


class LlmTimeoutClassificationTest(unittest.TestCase):
    def test_pre_fix_external_structure_tree_fails(self):
        problems = check.run(_tree(_base()))
        self.assertEqual(1, len(problems), problems)
        self.assertIn("external_integrations.py:5: get_llm('external_structure') has no declared deadline", problems[0])

    def test_fixed_tree_passes(self):
        fixed = PRE_FIX_MODEL_CONFIG.replace("'memory_l1'}", "'memory_l1', 'external_structure'}")
        self.assertEqual([], check.run(_tree(_base(fixed))))

    def test_explicit_request_timeout_exempts_a_call_site(self):
        files = _base()
        files['backend/utils/llm/external_integrations.py'] = (
            "from utils.llm.clients import get_llm\nget_llm('external_structure', request_timeout=60)\n"
        )
        self.assertEqual([], check.run(_tree(files)))

    def test_feature_in_both_sets_fails(self):
        both = PRE_FIX_MODEL_CONFIG.replace("{'memories'}", "{'memories', 'memory_l1', 'external_structure'}")
        problems = check.run(_tree(_base(both)))
        self.assertEqual(1, len(problems), problems)
        self.assertIn(
            "'memory_l1' is in both _FOREGROUND_TIMEOUT_FEATURES and _BACKGROUND_TIMEOUT_FEATURES", problems[0]
        )

    def test_stale_set_entry_fails(self):
        stale = PRE_FIX_MODEL_CONFIG.replace("{'memories'}", "{'memories', 'external_structure', 'retired'}")
        problems = check.run(_tree(_base(stale)))
        self.assertEqual(1, len(problems), problems)
        self.assertIn("_BACKGROUND_TIMEOUT_FEATURES lists 'retired'", problems[0])

    def test_missing_background_set_fails(self):
        problems = check.run(_tree(_base("_FOREGROUND_TIMEOUT_FEATURES = frozenset({'x'})\n")))
        self.assertEqual(1, len(problems), problems)
        self.assertIn('_BACKGROUND_TIMEOUT_FEATURES must be a module-level literal frozenset', problems[0])

    def test_tests_and_cast_aliases(self):
        files = _base(PRE_FIX_MODEL_CONFIG.replace("'memory_l1'}", "'memory_l1', 'external_structure'}"))
        files['backend/tests/unit/test_x.py'] = "get_llm('made_up_feature')\n"
        files['backend/utils/llm/working.py'] = (
            "from typing import Any, cast\nfrom utils.llm.clients import get_llm\n"
            "factory = cast(Any, get_llm)\nfactory('unclassified_feature')\n"
        )
        problems = check.run(_tree(files))
        self.assertEqual(1, len(problems), problems)
        self.assertIn("working.py:4: get_llm('unclassified_feature')", problems[0])

    def test_dynamic_features_resolve_through_conditionals_and_defaults(self):
        # Panel F1 shapes: persona.py picks a feature with a conditional; judge.py takes a
        # keyword default from a module constant. Both must be classified, not skipped.
        files = _base(PRE_FIX_MODEL_CONFIG.replace("'memory_l1'}", "'memory_l1', 'external_structure'}"))
        files['backend/utils/llm/persona.py'] = (
            "from utils.llm.clients import get_llm\n"
            "def answer(app):\n"
            "    feature = 'persona_chat_premium' if app.premium else 'persona_chat'\n"
            "    return get_llm(feature, streaming=True)\n"
        )
        files['backend/utils/screen_frames/judge.py'] = (
            "from utils.llm.clients import get_llm\n"
            "_JUDGE_FEATURE = 'screen_frame_judge'\n"
            "def judge_frame(uid, *, model_feature=_JUDGE_FEATURE):\n"
            "    return get_llm(model_feature)\n"
        )
        problems = check.run(_tree(files))
        self.assertEqual(3, len(problems), problems)
        self.assertTrue(any("persona.py:4: get_llm('persona_chat')" in p for p in problems), problems)
        self.assertTrue(any("persona.py:4: get_llm('persona_chat_premium')" in p for p in problems), problems)
        self.assertTrue(any("judge.py:4: get_llm('screen_frame_judge')" in p for p in problems), problems)

    def test_unresolvable_feature_fails_unless_timeout_is_explicit(self):
        files = _base(PRE_FIX_MODEL_CONFIG.replace("'memory_l1'}", "'memory_l1', 'external_structure'}"))
        files['backend/utils/llm/dynamic.py'] = (
            "from utils.llm.clients import get_llm\n"
            "def run(feature):\n"
            "    return get_llm(feature)\n"
            "def run_timed(feature):\n"
            "    return get_llm(feature, request_timeout=30)\n"
        )
        problems = check.run(_tree(files))
        self.assertEqual(1, len(problems), problems)
        self.assertIn('dynamic.py:3: get_llm feature cannot be resolved', problems[0])


if __name__ == '__main__':
    unittest.main()
