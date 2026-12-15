"""Deterministic style-feature consistency check for per-person ``user_voice`` drafts.

Given a user's historical lines to a specific person, a held-out real line, an
unstyled AI draft, and a user-voice polished draft, checks whether the four
tracked surface style features (ending punctuation, ``!`` count, emoji rate,
and opening casing) diverge more than the held-out real line. This is a
deterministic feature consistency check, not an independent blind judge.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.llm.user_voice import (  # noqa: E402
    UserVoiceProfile,
    build_user_voice_profile,
    polish_draft_in_user_voice,
)


def style_distance_from_profile(line: str, profile: UserVoiceProfile) -> float:
    """Compute a deterministic style divergence score (0.0 = matches user voice)."""
    single_profile = build_user_voice_profile(
        messages=[line],
        person_id=profile.person_id,
        person_name=profile.person_name,
        recipient=profile.recipient,
    )
    penalty = 0.0
    if single_profile.dominant_ending != profile.dominant_ending:
        penalty += 1.0
    excl_count = line.count('!')
    if excl_count > profile.max_exclamations_per_line:
        penalty += 1.0 * (excl_count - profile.max_exclamations_per_line)
    if profile.emoji_rate == 0.0 and single_profile.emoji_rate > 0.0:
        penalty += 1.0
    if (profile.lowercase_start_rate >= 0.7) != (single_profile.lowercase_start_rate >= 0.7):
        penalty += 0.5
    return round(penalty, 3)


def evaluate_fixtures(fixtures_path: Path) -> Dict[str, Any]:
    cases: List[Dict[str, Any]] = json.loads(fixtures_path.read_text(encoding='utf-8'))
    results: List[Dict[str, Any]] = []
    unstyled_exceeds_count = 0
    polished_within_count = 0

    for case in cases:
        profile = build_user_voice_profile(
            messages=case['history'],
            person_id=case['person_id'],
            person_name=case['person_name'],
            recipient=case['recipient'],
        )
        real_line = case['real_held_out_line']
        unstyled = case['ai_unstyled_draft']
        polished = polish_draft_in_user_voice(case['voice_seeded_draft'], profile)

        real_dist = style_distance_from_profile(real_line, profile)
        unstyled_dist = style_distance_from_profile(unstyled, profile)
        polished_dist = style_distance_from_profile(polished, profile)

        # Deterministic surface-feature comparison against the held-out real line.
        unstyled_exceeds_real = unstyled_dist > real_dist
        polished_within_real = polished_dist <= real_dist

        if unstyled_exceeds_real:
            unstyled_exceeds_count += 1
        if polished_within_real:
            polished_within_count += 1

        results.append(
            {
                'id': case['id'],
                'real_line': real_line,
                'unstyled_draft': unstyled,
                'polished_draft': polished,
                'real_distance': real_dist,
                'unstyled_distance': unstyled_dist,
                'polished_distance': polished_dist,
                'unstyled_exceeds_real_feature_distance': unstyled_exceeds_real,
                'polished_within_real_feature_distance': polished_within_real,
            }
        )

    return {
        'total_cases': len(cases),
        'unstyled_exceeds_real_feature_distance_count': unstyled_exceeds_count,
        'polished_within_real_feature_distance_count': polished_within_count,
        'cases': results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='Run deterministic user_voice feature consistency check.')
    parser.add_argument(
        '--fixtures',
        type=Path,
        default=Path(__file__).with_name('fixtures.json'),
        help='Path to fixtures.json',
    )
    args = parser.parse_args()
    summary = evaluate_fixtures(args.fixtures)
    print(json.dumps(summary, indent=2))
    if summary['polished_within_real_feature_distance_count'] != summary['total_cases']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
