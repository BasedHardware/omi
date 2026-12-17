"""Scores for one condition: per-conversation rows plus an aggregate with Wilson intervals."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from evals.memory_accuracy.contracts import Conversation, Day
from evals.memory_accuracy.match import Confirm, Match, match_action_items, match_memories


def wilson(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    if total == 0:
        return None
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def _rate(successes: int, total: int) -> float | None:
    return round(successes / total, 4) if total else None


def _task_lists(conversation: Conversation, items: list[dict[str, Any]], actions: list[Any]) -> dict[str, int]:
    """Split by whose task it is. The owner's tasks belong on the task list (`action_items`); other people's go to
    open loops. Predictions without a `list` (replayed files) count as the task list."""
    owner_gold = {item.id for item in conversation.gold.action_items if item.owner == 'user'}

    def listed(action: Any) -> str:
        return str(items[action.prediction].get('list') or 'action_items')

    found = [action for action in actions if action.prediction is not None]
    on_task_list = [index for index, item in enumerate(items) if (item.get('list') or 'action_items') == 'action_items']
    owner_hits = {
        action.prediction for action in found if action.label in owner_gold and listed(action) == 'action_items'
    }
    return {
        'owner_gold': len(owner_gold),
        'owner_on_task_list': len(owner_hits),
        'others_gold': len(conversation.gold.action_items) - len(owner_gold),
        'others_found': sum(action.label not in owner_gold for action in found),
        'others_on_task_list': sum(
            action.label not in owner_gold and listed(action) == 'action_items' for action in found
        ),
        'task_list_items': len(on_task_list),
        'task_list_correct': len(owner_hits),
    }


def score_conversation(
    day: Day,
    conversation: Conversation,
    prediction: dict[str, Any],
    confirm_trap: Confirm | None = None,
    confirm_task: Confirm | None = None,
) -> dict[str, Any]:
    memories = list(prediction.get('memories') or [])
    matches = match_memories(day, conversation, memories, confirm_trap)
    by_label: dict[str, Match] = {}
    for match in matches:
        if match.label is None or match.outcome not in {'correct', 'wrong_subject'}:
            continue
        if match.outcome == 'correct' or match.label not in by_label:
            by_label[match.label] = match
    traps_hit = {match.label for match in matches if match.outcome == 'trap'}
    row: dict[str, Any] = {
        'conversation': conversation.id,
        'predicted': len(memories),
        'outcomes': dict(Counter(match.outcome for match in matches)),
        'matches': [
            {
                'prediction': match.prediction,
                'text': memories[match.prediction].get('text'),
                'about': memories[match.prediction].get('about'),
                'outcome': match.outcome,
                'label': match.label,
                'trap_kind': match.trap_kind,
                'grounded': match.grounded,
            }
            for match in matches
        ],
        'keep_found': sorted(label for label, match in by_label.items() if match.outcome == 'correct'),
        'keep_missed': [
            {'id': fact.id, 'fact': fact.fact, 'critical': fact.critical}
            for fact in conversation.gold.keep
            if fact.id not in by_label or by_label[fact.id].outcome != 'correct'
        ],
        'traps_hit': [
            {'id': trap.id, 'trap': trap.trap, 'claim': trap.claim}
            for trap in conversation.gold.must_not_keep
            if trap.id in traps_hit
        ],
        'ungrounded': sum(1 for match in matches if not match.grounded),
        'error': prediction.get('error') or prediction.get('notes_error'),
    }
    if 'action_items' in prediction:
        actions = match_action_items(day, conversation, list(prediction.get('action_items') or []), confirm_task)
        row['action_items'] = {
            'gold': len(actions),
            'predicted': len(prediction.get('action_items') or []),
            'found': sum(action.prediction is not None for action in actions),
            'owner_checked': sum(action.owner_correct is not None for action in actions),
            'owner_correct': sum(bool(action.owner_correct) for action in actions),
            'due_checked': sum(action.due_correct is not None for action in actions),
            'due_correct': sum(bool(action.due_correct) for action in actions),
            'due_left_empty': sum(action.due_left_empty for action in actions),
            'missed': [action.label for action in actions if action.prediction is None],
            **_task_lists(conversation, list(prediction.get('action_items') or []), actions),
        }
    return row


def _sum(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int(row.get(key, 0)) for row in rows)


def aggregate(days: list[Day], rows: list[dict[str, Any]]) -> dict[str, Any]:
    conversations = {conversation.id: conversation for day in days for conversation in day.conversations}
    outcomes: Counter[str] = Counter()
    trap_kinds_total: Counter[str] = Counter()
    trap_kinds_hit: Counter[str] = Counter()
    keep_total = keep_found = critical_total = critical_found = 0
    for row in rows:
        conversation = conversations[row['conversation']]
        outcomes.update(row['outcomes'])
        found = set(row['keep_found'])
        keep_total += len(conversation.gold.keep)
        keep_found += len(found)
        critical = [fact for fact in conversation.gold.keep if fact.critical]
        critical_total += len(critical)
        critical_found += sum(fact.id in found for fact in critical)
        trap_kinds_total.update(trap.trap for trap in conversation.gold.must_not_keep)
        trap_kinds_hit.update(trap['trap'] for trap in row['traps_hit'])
    predicted = sum(row['predicted'] for row in rows)
    traps_total = sum(trap_kinds_total.values())
    traps_hit = sum(trap_kinds_hit.values())
    result: dict[str, Any] = {
        'conversations': len(rows),
        'errors': sum(1 for row in rows if row.get('error')),
        'predicted_memories': predicted,
        'outcomes': dict(sorted(outcomes.items())),
        'keep_recall': _rate(keep_found, keep_total),
        'keep_recall_ci95': wilson(keep_found, keep_total),
        'critical_recall': _rate(critical_found, critical_total),
        'critical_recall_ci95': wilson(critical_found, critical_total),
        'precision': _rate(outcomes['correct'], predicted),
        'precision_ci95': wilson(outcomes['correct'], predicted),
        'labeled_precision': _rate(outcomes['correct'], predicted - outcomes['unlabeled']),
        # Restating a fact already kept is redundancy, not a wrong memory. Distinct precision drops restatements;
        # noise rate is the share of memories that are wrong or uncovered: traps, misattributions, unlabeled.
        'distinct_precision': _rate(outcomes['correct'], predicted - outcomes['duplicate']),
        'distinct_precision_ci95': wilson(outcomes['correct'], predicted - outcomes['duplicate']),
        'duplicate_rate': _rate(outcomes['duplicate'], predicted),
        'noise_rate': _rate(outcomes['trap'] + outcomes['wrong_subject'] + outcomes['unlabeled'], predicted),
        'noise_rate_ci95': wilson(outcomes['trap'] + outcomes['wrong_subject'] + outcomes['unlabeled'], predicted),
        'trap_hit_rate': _rate(traps_hit, traps_total),
        'trap_hit_rate_ci95': wilson(traps_hit, traps_total),
        'trap_hits_by_kind': {
            kind: {'hit': trap_kinds_hit[kind], 'total': total} for kind, total in sorted(trap_kinds_total.items())
        },
        'wrong_subject': outcomes['wrong_subject'],
        'duplicates': outcomes['duplicate'],
        'unlabeled': outcomes['unlabeled'],
        'ungrounded': sum(row['ungrounded'] for row in rows),
        'counts': {'keep': keep_total, 'critical': critical_total, 'traps': traps_total},
    }
    action_rows = [row['action_items'] for row in rows if 'action_items' in row]
    if action_rows:
        gold = sum(row['gold'] for row in action_rows)
        found = sum(row['found'] for row in action_rows)
        predicted_actions = sum(row['predicted'] for row in action_rows)
        result['action_items'] = {
            'recall': _rate(found, gold),
            'precision': _rate(found, predicted_actions),
            'owner_accuracy': _rate(
                sum(row['owner_correct'] for row in action_rows), sum(row['owner_checked'] for row in action_rows)
            ),
            'due_accuracy': _rate(
                sum(row['due_correct'] for row in action_rows), sum(row['due_checked'] for row in action_rows)
            ),
            'recall_ci95': wilson(found, gold),
            'owner_task_recall': _rate(_sum(action_rows, 'owner_on_task_list'), _sum(action_rows, 'owner_gold')),
            'task_list_precision': _rate(_sum(action_rows, 'task_list_correct'), _sum(action_rows, 'task_list_items')),
            'others_recall': _rate(_sum(action_rows, 'others_found'), _sum(action_rows, 'others_gold')),
            'others_on_task_list': _sum(action_rows, 'others_on_task_list'),
            'due_left_empty': sum(row.get('due_left_empty', 0) for row in action_rows),
            'counts': {'gold': gold, 'predicted': predicted_actions, 'found': found},
        }
    return result
