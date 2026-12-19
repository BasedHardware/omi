"""The gateway's Flex switches are set twice for prod: the runtime_env overlay and the Helm chart. They must agree."""

from pathlib import Path

import yaml

BACKEND = Path(__file__).resolve().parents[2]
FLEX_KEYS = (
    'LLM_GATEWAY_BACKGROUND_FLEX_RETRY',
    'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX',
    'LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX',
    'LLM_GATEWAY_FLEX_FIRST_LANES',
    'LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS',
)


def _manifest_env():
    manifest = yaml.safe_load((BACKEND / 'deploy/runtime_env.yaml').read_text())
    env = manifest['environments']['prod']['llm_gateway']['env']
    return {key: str(env[key]['value']) for key in FLEX_KEYS if key in env}


def _chart_env():
    chart = yaml.safe_load((BACKEND / 'charts/llm-gateway/prod_omi_llm_gateway_values.yaml').read_text())
    return {row['name']: str(row['value']) for row in chart['env'] if row['name'] in FLEX_KEYS}


def test_prod_gateway_flex_switches_match_between_overlay_and_chart():
    assert _manifest_env() == _chart_env()


def test_conv_structure_is_not_a_prod_flex_first_lane():
    # Margin 2026-12-10 (SCA-3599, #26265): conv-structure Flex timed out on its 57s budget; it stays Standard.
    lanes = _chart_env().get('LLM_GATEWAY_FLEX_FIRST_LANES')
    assert lanes is not None
    assert 'omi:auto:conv-structure' not in {lane.strip() for lane in lanes.split(',')}


def test_background_first_lanes_are_enabled_in_prod():
    lanes = set(_chart_env()['LLM_GATEWAY_FLEX_FIRST_LANES'].split(','))
    assert {'omi:auto:conversation-v3-outline', 'omi:auto:conv-app-result', 'omi:auto:conv-action-items'} <= lanes
