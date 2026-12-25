"""Evidence association into durable workflow workstreams."""

import hashlib
import json
import logging
from collections.abc import Callable
from typing import Any, Optional, Protocol, cast

from config.llm_spend import pinecone_enabled
import database.workstreams as workstreams_db
from database.vector_db import (
    delete_workstream_association_vector,
    query_workstream_association_candidates,
)
from models.workstream import (
    Workstream,
    WorkstreamEventCreate,
    WorkstreamEventKind,
    WorkstreamSensitivity,
    WorkstreamStatus,
)
from models.workstream_association import (
    AssociationAdjudicationInput,
    AssociationCandidateView,
    AssociationEvidence,
    AssociationJudgment,
    AssociationOutcome,
    AssociationOutcomeKind,
    AssociationReason,
)
from utils.llm.gateway_client import invoke_chat_structured_gateway
from utils.metrics import TASK_WORKSTREAM_ASSOCIATION_TOTAL
from utils.retrieval.token_overlap import rank_by_overlap
from utils.task_intelligence.workstream_index import rebuild_workstream_association_index

ASSOCIATION_POLICY_VERSION = 'association.v1'
ASSOCIATION_TOP_K = 5

AssociationTelemetry = Callable[[AssociationOutcomeKind], None]
logger = logging.getLogger(__name__)


class AssociationAdjudicator(Protocol):
    def __call__(self, request: AssociationAdjudicationInput) -> AssociationJudgment: ...


ASSOCIATION_PROMPT_V1 = """You associate one minimized canonical-memory evidence summary with an existing workstream.

Workstreams cluster by intent and outcome, not entity overlap. Select a workstream
only when the evidence advances, changes, blocks, unblocks, or stales that exact
objective. A person or company name alone is never enough. If the evidence belongs
but is immaterial, return that workstream with material=false and reason=immaterial.
If no candidate clearly matches, return no workstream and reason=no_match or ambiguous.
For a material match, event_summary is required: express only the new state change in
500 characters or fewer. It must be a fresh minimized abstraction, never a copy of
the evidence summary. For every non-material result, omit event_summary.

Input JSON:
{payload}
"""


def _default_adjudicator(request: AssociationAdjudicationInput) -> AssociationJudgment:
    prompt = ASSOCIATION_PROMPT_V1.format(payload=request.model_dump_json())
    result = invoke_chat_structured_gateway(
        prompt,
        AssociationJudgment,
        feature='workstream_association',
    )
    if result is None:
        return AssociationJudgment(material=False, reason=AssociationReason.model_unavailable)
    return AssociationJudgment.model_validate(result)


_LEXICAL_WORKSTREAM_SCAN = 100


def retrieve_workstream_candidate_ids(
    uid: str, summary: str, *, account_generation: int = 0, limit: int = ASSOCIATION_TOP_K
) -> list[str]:
    """Vector candidates, or with Pinecone off the open workstreams ranked by term overlap."""
    if pinecone_enabled():
        return query_workstream_association_candidates(uid, summary, account_generation=account_generation, limit=limit)
    if not summary.strip():
        return []
    open_workstreams = workstreams_db.list_open_workstreams(
        uid, limit=_LEXICAL_WORKSTREAM_SCAN, account_generation=account_generation
    )
    ranked = rank_by_overlap(
        summary,
        open_workstreams,
        lambda item: f'{item.objective} {item.current_state_summary}',
        limit=limit,
    )
    ids = [item.workstream_id for item, _score in ranked]
    # Few open workstreams: let the adjudicator see the newest ones even without shared terms.
    for item in open_workstreams:
        if len(ids) >= limit:
            break
        if item.workstream_id not in ids:
            ids.append(item.workstream_id)
    return ids


def _association_idempotency_key(evidence: AssociationEvidence, workstream_id: str) -> str:
    refs = [
        {
            'kind': ref.kind.value,
            'id': ref.id,
            'version': ref.version,
            'scope': ref.scope.value,
            'device_id': ref.device_id,
        }
        for ref in evidence.evidence_refs
    ]
    conversation_refs = [ref for ref in refs if ref['kind'] == 'conversation']
    if conversation_refs:
        refs = conversation_refs
    payload = json.dumps(
        {'policy': ASSOCIATION_POLICY_VERSION, 'workstream_id': workstream_id, 'refs': refs},
        sort_keys=True,
        separators=(',', ':'),
    )
    return f'association_{hashlib.sha256(payload.encode("utf-8")).hexdigest()[:40]}'


def associate_workflow_evidence(
    uid: str,
    evidence: AssociationEvidence,
    *,
    account_generation: Optional[int] = None,
    firestore_client: Any = None,
    retrieve_ids: Callable[..., list[str]] = retrieve_workstream_candidate_ids,
    hydrate: Callable[..., Optional[Workstream]] = workstreams_db.get_workstream,
    purge_stale: Callable[..., bool] = delete_workstream_association_vector,
    adjudicate: AssociationAdjudicator = _default_adjudicator,
    append_event: Callable[..., Any] = workstreams_db.append_workstream_event,
    telemetry: Optional[AssociationTelemetry] = None,
) -> AssociationOutcome:
    """Retrieve, hydrate, adjudicate, and append one minimized material event."""

    def finish(outcome: AssociationOutcome) -> AssociationOutcome:
        reason = outcome.judgment_reason.value if outcome.judgment_reason else 'none'
        TASK_WORKSTREAM_ASSOCIATION_TOTAL.labels(outcome=outcome.outcome.value, reason=reason).inc()
        logger.info(
            'workstream_association outcome=%s reason=%s retrieved_ids=%s hydrated_ids=%s workstream_id=%s',
            outcome.outcome.value,
            reason,
            outcome.retrieved_candidate_ids,
            outcome.hydrated_candidate_ids,
            outcome.workstream_id or 'none',
        )
        if telemetry is not None:
            telemetry(outcome.outcome)
        return outcome

    control = workstreams_db.get_task_workflow_control(uid, firestore_client=firestore_client)

    target_generation = control.account_generation if account_generation is None else account_generation
    if target_generation != control.account_generation:
        raise workstreams_db.WorkstreamGenerationMismatchError('account generation mismatch')
    retrieved_ids = list(
        dict.fromkeys(
            retrieve_ids(
                uid,
                evidence.summary,
                account_generation=target_generation,
                limit=ASSOCIATION_TOP_K,
            )
        )
    )
    candidates: list[Workstream] = []
    for workstream_id in retrieved_ids:
        workstream = hydrate(
            uid,
            workstream_id,
            account_generation=target_generation,
            firestore_client=firestore_client,
        )
        if workstream is None or workstream.status != WorkstreamStatus.open:
            purge_stale(uid, workstream_id, account_generation=target_generation)
            continue
        candidates.append(workstream)
        if len(candidates) == ASSOCIATION_TOP_K:
            break
    hydrated_ids = [item.workstream_id for item in candidates]
    if not candidates:
        return finish(
            AssociationOutcome(
                outcome=AssociationOutcomeKind.no_candidates,
                retrieved_candidate_ids=retrieved_ids,
            )
        )

    request = AssociationAdjudicationInput(
        evidence_summary=evidence.summary,
        candidates=[
            AssociationCandidateView(
                workstream_id=item.workstream_id,
                objective=item.objective,
                current_state_summary=item.current_state_summary,
            )
            for item in candidates
        ],
    )
    judgment = adjudicate(request)
    if judgment.workstream_id not in set(hydrated_ids):
        return finish(
            AssociationOutcome(
                outcome=AssociationOutcomeKind.no_match,
                retrieved_candidate_ids=retrieved_ids,
                hydrated_candidate_ids=hydrated_ids,
                judgment_reason=judgment.reason,
            )
        )
    if not judgment.material:
        return finish(
            AssociationOutcome(
                outcome=AssociationOutcomeKind.immaterial,
                retrieved_candidate_ids=retrieved_ids,
                hydrated_candidate_ids=hydrated_ids,
                workstream_id=judgment.workstream_id,
                judgment_reason=judgment.reason,
            )
        )

    normalized_evidence = ' '.join(evidence.summary.casefold().split())
    normalized_event = ' '.join(cast(str, judgment.event_summary).casefold().split())
    if normalized_event in normalized_evidence or normalized_evidence in normalized_event:
        return finish(
            AssociationOutcome(
                outcome=AssociationOutcomeKind.minimization_rejected,
                retrieved_candidate_ids=retrieved_ids,
                hydrated_candidate_ids=hydrated_ids,
                workstream_id=judgment.workstream_id,
                judgment_reason=judgment.reason,
            )
        )
    event = append_event(
        uid,
        judgment.workstream_id,
        WorkstreamEventCreate(
            kind=WorkstreamEventKind.system,
            summary=cast(str, judgment.event_summary),
            evidence_refs=evidence.evidence_refs,
            sensitivity=WorkstreamSensitivity.normal,
        ),
        idempotency_key=_association_idempotency_key(evidence, judgment.workstream_id),
        account_generation=target_generation,
        firestore_client=firestore_client,
        required_status=WorkstreamStatus.open,
    )
    return finish(
        AssociationOutcome(
            outcome=AssociationOutcomeKind.appended,
            retrieved_candidate_ids=retrieved_ids,
            hydrated_candidate_ids=hydrated_ids,
            workstream_id=judgment.workstream_id,
            event_id=event.event_id,
            judgment_reason=judgment.reason,
        )
    )


__all__ = [
    'ASSOCIATION_POLICY_VERSION',
    'ASSOCIATION_PROMPT_V1',
    'associate_workflow_evidence',
    'associate_canonical_evidence',
    'rebuild_workstream_association_index',
]


def associate_canonical_evidence(*args: Any, **kwargs: Any) -> AssociationOutcome:
    """Deprecated compatibility alias for :func:`associate_workflow_evidence`.

    The old symbol remains import-compatible for released/non-owned callers;
    all new task code should use the neutral workflow entrypoint.
    """

    return associate_workflow_evidence(*args, **kwargs)
