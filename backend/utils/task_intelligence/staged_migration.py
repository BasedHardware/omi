"""Historical staged-task projection helpers.

A row is converted only when a user explicitly mutates it through the released
staged-task routes.
"""

from datetime import datetime, timezone
from typing import Any

from models.action_item import EvidenceKind, EvidenceRef, EvidenceScope, TaskCreatePayload, TaskOwner, TaskPriority
from models.candidate import (
    CandidateAction,
    CandidateCompatibilityMetadata,
    CandidateCreate,
    CandidateSubjectKind,
)


def _aware(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def proposal_from_legacy_staged(row: dict[str, Any]) -> CandidateCreate:
    priority_value = row.get('priority')
    priority = TaskPriority(priority_value) if priority_value in {item.value for item in TaskPriority} else None
    payload = TaskCreatePayload(
        description=row.get('description', ''),
        owner=TaskOwner.unknown,
        due_at=_aware(row.get('due_at')),
        priority=priority,
    )
    return CandidateCreate.model_validate(
        {
            'subject_kind': CandidateSubjectKind.task,
            'proposed_action': CandidateAction.create,
            'task_change': payload,
            'capture_confidence': 0.5,
            'ownership_confidence': 0.5,
            'evidence_refs': [
                EvidenceRef(
                    kind=EvidenceKind.external,
                    id=f'legacy-staged-{row["id"]}',
                    scope=EvidenceScope.canonical,
                )
            ],
            'source_surface': 'legacy_staged',
            'compatibility': (
                CandidateCompatibilityMetadata(
                    metadata=row.get('metadata'),
                    category=row.get('category'),
                    relevance_score=row.get('relevance_score'),
                )
                if any(row.get(field) is not None for field in ('metadata', 'category', 'relevance_score'))
                else None
            ),
        }
    )


__all__ = ['proposal_from_legacy_staged']
