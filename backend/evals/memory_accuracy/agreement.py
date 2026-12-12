"""Agreement between the author's gold and the blind second pass in labels/second_pass/.

The second pass is scored with the same matcher used for model output: its keep facts are treated as predictions
against the author's gold. Disagreements are listed for adjudication; the summary is written to
labels/agreement.json and folded into manifest.json.
"""

from __future__ import annotations

import json
from typing import Any

from evals.memory_accuracy.contracts import ROOT, Day, load_day, load_days
from evals.memory_accuracy.match import match_action_items, match_memories

SECOND_PASS_DIR = ROOT / 'labels' / 'second_pass'
AGREEMENT = ROOT / 'labels' / 'agreement.json'


def _about(day: Day, about: str) -> str:
    person = day.person(about)
    return 'the user' if about == 'user' else person.name if person else about


def compare_day(author: Day, second: Day) -> dict[str, Any]:
    rows: dict[str, Any] = {
        'author_keep': 0,
        'author_keep_found': 0,
        'second_keep': 0,
        'second_keep_conflicting': 0,
        'second_keep_unlabeled': 0,
        'author_actions': 0,
        'author_actions_found': 0,
        'disagreements': [],
    }
    second_conversations = {conversation.id: conversation for conversation in second.conversations}
    for conversation in author.conversations:
        other = second_conversations[conversation.id]
        segments = {segment.id: segment.text for segment in conversation.segments}
        predictions = [
            {
                'text': fact.fact,
                'about': _about(author, fact.about),
                'evidence_quotes': [segments[segment_id] for segment_id in fact.evidence],
            }
            for fact in other.gold.keep
        ]
        matches = match_memories(author, conversation, predictions)
        found = {match.label for match in matches if match.outcome == 'correct'}
        rows['author_keep'] += len(conversation.gold.keep)
        rows['author_keep_found'] += len(found)
        rows['second_keep'] += len(predictions)
        for match, fact in zip(matches, other.gold.keep):
            if match.outcome in {'trap', 'wrong_subject'}:
                rows['second_keep_conflicting'] += 1
                rows['disagreements'].append(
                    {
                        'conversation': conversation.id,
                        'kind': f'second_keeps_{match.outcome}',
                        'label': match.label,
                        'second': fact.fact,
                    }
                )
            elif match.outcome == 'unlabeled':
                rows['second_keep_unlabeled'] += 1
                rows['disagreements'].append(
                    {'conversation': conversation.id, 'kind': 'second_only_keep', 'second': fact.fact}
                )
        for fact in conversation.gold.keep:
            if fact.id not in found:
                rows['disagreements'].append(
                    {'conversation': conversation.id, 'kind': 'author_only_keep', 'label': fact.id, 'author': fact.fact}
                )
        actions = match_action_items(
            author,
            conversation,
            [{'description': item.task} for item in other.gold.action_items],
        )
        rows['author_actions'] += len(actions)
        rows['author_actions_found'] += sum(action.prediction is not None for action in actions)
    return rows


def main() -> int:
    totals: dict[str, Any] = {}
    disagreements: list[dict[str, Any]] = []
    days = load_days()
    for day in days:
        path = SECOND_PASS_DIR / f'{day.id}.json'
        if not path.exists():
            raise SystemExit(f'missing second pass for {day.id}')
        result = compare_day(day, load_day(path))
        disagreements.extend(result.pop('disagreements'))
        for key, value in result.items():
            totals[key] = totals.get(key, 0) + value
    summary = {
        'days': len(days),
        'keep_agreement': round(totals['author_keep_found'] / totals['author_keep'], 4),
        'second_keep_conflicts': totals['second_keep_conflicting'],
        'second_only_keep': totals['second_keep_unlabeled'],
        'action_item_agreement': round(totals['author_actions_found'] / totals['author_actions'], 4),
        'counts': totals,
        'disagreements': len(disagreements),
    }
    AGREEMENT.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    (ROOT / 'labels' / 'disagreements.jsonl').write_text(
        ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in disagreements), encoding='utf-8'
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
