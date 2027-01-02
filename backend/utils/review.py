"""Unified Review orchestration; source lifecycles retain their existing owners."""

from database import conversation_markers, conversation_sources
from utils.action_item_visibility import primary_source, task_sources, task_visible
from utils.conversations import generation_disclosure, media_disclosure
from utils.conversations.layer import read_live_product
from models.agent_refs import base_ref
from datetime import datetime, timedelta, timezone
from typing import Sequence

from database import candidates, conversations, review_changes, review_store as store
from database.legal_holds import DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from database.transcript_part_retirement import TranscriptRetirementQueueFull
from models.action_item import TaskCreatePayload
from models.review_context import enrich_spelling
from models.candidate import CandidateAction, CandidateStatus, CandidateSubjectKind
from models.review import (
    ChangeRef,
    ReviewEvidence,
    PersonRef,
    ReviewAnswer,
    ReviewAnswerV2,
    ReviewAnswerReceipt,
    ReviewChange,
    ReviewItem,
    ReviewItemV2,
    ReviewItemsResponse,
    ReviewItemsResponseV2,
    SamePersonItem,
    SpeakerItem,
    TaskItem,
    TranscriptLine,
)
from models.speaker_tag_prompts import SpeakerTagPrompt, SpeakerTagPromptAnswer, SpeakerTagPromptAnswerRequest
from utils import entity_pages
from utils.speakers.display import display_participants
from utils.speaker_tag_prompts import service as speakers
from utils.task_intelligence import candidate_service
from config.dream_agent import eligible
from utils.task_intelligence.task_links import TaskLinkValidationError


def dream_visible(uid: str) -> bool:
    user = store.user(uid).get().to_dict() or {}
    return eligible(uid, user)


def one_line(text: str | None, limit: int = 180) -> str | None:
    return ' '.join(text.split())[:limit] if text else None


def rank_review_items(items: Sequence[ReviewItem | ReviewItemV2], remaining: int) -> list[ReviewItem | ReviewItemV2]:
    """Phase 1 heuristic: identity resolution wins by number of conversations unlocked.

    Speaker: 4 × affected conversations, identity merge: 3 × combined conversations,
    spelling: 2, task: 1. Stable oldest-first/id tie break. No LLM or paid computation.
    """

    def value(item):
        if item.speaker:
            return 4 * item.speaker.affected_conversation_count
        if item.same_person:
            return 3 * max(1, item.same_person.left.conversation_count + item.same_person.right.conversation_count)
        return 2 if item.spelling else 1

    return sorted(items, key=lambda item: (-value(item), item.created_at, item.item_id))[: min(3, max(0, remaining))]


def _review_conversation(uid, cid, status=None):
    try:
        return _current_conversation(uid, cid)
    except (
        conversation_markers.ConversationMarkersUnavailable,
        media_disclosure.CardUnreadable,
        *media_disclosure.READ_ERRORS,
    ):
        if status is None:
            raise
        status['incomplete'] = True
        return None


def _current_conversation(uid, cid):
    if not conversation_markers.valid_marker_id(cid):
        return None
    row = read_live_product(conversations.get_conversation, uid, cid, include_transcript_decode_status=True)
    if not row or not conversations.is_visible_conversation(row):
        return None
    row.setdefault('id', cid)
    return row if generation_disclosure.whole(uid, row, raise_on_unavailable=True) else None


def _speaker_item(uid: str, prompt: SpeakerTagPrompt, status=None) -> ReviewItem | None:
    conversation = _review_conversation(uid, prompt.conversation_id, status)
    if not conversation:
        return None
    segments = conversation.get('transcript_segments') or []
    target = set(prompt.segment_ids)
    target_index = next((i for i, s in enumerate(segments) if s.get('id') in target), 0)
    start = conversation.get('started_at') or conversation.get('created_at') or datetime.now(timezone.utc)
    context = []
    display = display_participants(segments, resolution=conversation.get('speaker_resolution'))
    for segment in segments[max(0, target_index - 1) : max(0, target_index - 1) + 3]:
        # Generic labels avoid leaking inferred names in a question quote/context.
        context.append(
            TranscriptLine(
                speaker_label=display.label(segment),
                text=one_line(segment.get('text')) or '',
                at=start + timedelta(seconds=float(segment.get('start') or 0)),
                is_target=segment.get('id') in target,
            )
        )
    # Existing prompts identify one conversation, not a voice cluster. Do not fabricate reach.
    return ReviewItem(
        item_id=f'speaker:{prompt.id}',
        kind='speaker',
        title='Who said this?',
        quote=one_line(prompt.excerpt),
        created_at=start,
        speaker=SpeakerItem(
            prompt_id=prompt.id,
            conversation_id=prompt.conversation_id,
            conversation_title=prompt.conversation_title,
            start=prompt.clip_start,
            end=prompt.clip_end,
            candidates=[PersonRef(person_id=c.person_id, name=c.name) for c in prompt.candidates[:3]],
            affected_conversation_count=1,
            context=context,
        ),
    )


def _task_item(uid: str, candidate, status=None) -> ReviewItem:
    payload = candidate.task_change
    workstream = (
        store.user(uid).collection('workstreams').document(candidate.workstream_id).get().to_dict()
        if candidate.workstream_id
        else None
    )
    evidence = None
    for ref in candidate.evidence_refs:
        if ref.kind.value != 'conversation':
            continue
        conversation = _review_conversation(uid, ref.id, status)
        if not conversation:
            continue
        segments = conversation.get('transcript_segments') or []
        segment = next((s for s in segments if s.get('id') in (ref.transcript_segment_ids or [])), None)
        quote = one_line(segment.get('text')) if segment else None
        if quote and segment is not None:
            evidence = ReviewEvidence(
                quote=quote,
                speaker_label=display_participants(segments).label(segment),
                at=conversation.get('started_at'),
                conversation_id=ref.id,
                conversation_title=(conversation.get('structured') or {}).get('title') or '',
            )
        break
    return ReviewItem(
        item_id=f'task:{candidate.candidate_id}',
        kind='task',
        title='Add this task?',
        quote=evidence.quote if evidence else None,
        created_at=candidate.created_at,
        task=TaskItem(
            candidate_id=candidate.candidate_id,
            description=payload.description,
            due_at=payload.due_at,
            workstream_id=candidate.workstream_id,
            workstream_title=workstream.get('title') if workstream else None,
            evidence=evidence,
        ),
    )


def _sources(uid: str, *, status=None) -> list[tuple[ReviewItem | ReviewItemV2, dict, str]]:
    from database.task_intelligence_control import get_task_workflow_control
    from utils.task_intelligence.chat_first_eligibility import resolve_task_intelligence_for_user

    result = []
    for prompt in speakers.get_prompts(uid).prompts:
        item = _speaker_item(uid, prompt, status)
        if item:
            source = prompt.model_dump(mode='python')
            result.append((item, source, store.fingerprint(source)))
    control = get_task_workflow_control(uid)
    rollout = resolve_task_intelligence_for_user(
        uid=uid, workflow_mode=control.workflow_mode, account_generation=control.account_generation
    )
    if rollout.intelligence_product_enabled:
        records = candidates.list_candidates(
            uid, status=CandidateStatus.pending, account_generation=control.account_generation, limit=100, offset=0
        )
        eligible = []
        for candidate in records:
            if (
                candidate.subject_kind != CandidateSubjectKind.task
                or candidate.proposed_action != CandidateAction.create
                or not isinstance(candidate.task_change, TaskCreatePayload)
                or candidates.candidate_has_lapsed(candidate, now=datetime.now(timezone.utc))
            ):
                continue
            source = candidate.model_dump(mode='python')
            eligible.append((candidate, source, task_sources(source)))
        merged = set()
        removed, unchecked = conversation_markers.list_visibility(
            uid, (key for _, _, group in eligible for key in group), merged=merged
        )
        remaining = {key for _, _, group in eligible for key in group} - removed - unchecked
        try:
            withheld = conversation_sources.withheld_sources(uid, remaining)
        except conversation_markers.ConversationMarkersUnavailable:
            unchecked.update(remaining)
            withheld = set()
        if unchecked and status is not None:
            status['incomplete'] = True
        for candidate, source, group in eligible:
            primary = primary_source(source, group)
            if unchecked.isdisjoint(group) and primary not in withheld and task_visible(source, removed, merged):
                hidden = removed | withheld
                if not hidden.isdisjoint(group):
                    refs = [
                        ref
                        for ref in candidate.evidence_refs
                        if ref.kind.value != 'conversation' or ref.id not in hidden
                    ]
                    candidate = candidate.model_copy(update={'evidence_refs': refs})
                result.append((_task_item(uid, candidate, status), source, store.fingerprint(source)))
    show_dream = dream_visible(uid)
    for proposal in store.list_proposals(uid):
        item = ReviewItemV2.model_validate(proposal['item'])
        if store.proposal_record_is_dream_origin(uid, proposal) and not show_dream:
            continue
        if (item.kind == 'agent_proposal' or item.agent_proposal) and not show_dream:
            continue
        if item.agent_proposal and not review_changes.agent_change_allowed(uid, proposal['source']['edit_key']):
            continue
        result.append((item, proposal.get('source', {}), proposal['evidence_version']))
    return result


def get_items(uid: str, *, include_agent_proposals: bool = False):
    remaining = store.remaining_today(uid)
    eligible = []
    status = {}
    if remaining:
        for item, source, version in _sources(uid, status=status):
            if item.kind == 'agent_proposal' and not include_agent_proposals:
                continue
            ref = base_ref(item.source_ref or '')
            if item.spelling and ref.startswith('conversations/'):
                current = _review_conversation(uid, ref.partition('/')[2], status)
                if not current:
                    continue
                # A queued context can contain lines withdrawn since it was offered.
                item = enrich_spelling(item, {**source, 'records': {ref: current}}, overwrite=True)
                if not item.spelling or not item.spelling.context:
                    continue
            if store.offer_item(uid, item, source, version):
                eligible.append(item)
    ranked = rank_review_items(eligible, remaining)
    if include_agent_proposals:
        return ReviewItemsResponseV2(
            items=[ReviewItemV2.model_validate(item.model_dump()) for item in ranked],
            remaining_today=remaining,
            **status,
        )
    return ReviewItemsResponse(
        items=[ReviewItem.model_validate(item.model_dump(exclude={'agent_proposal'})) for item in ranked],
        remaining_today=remaining,
        **status,
    )


def answer_item(uid: str, item_id: str, answer: ReviewAnswer | ReviewAnswerV2, *, schedule=None) -> ReviewAnswerReceipt:
    answer_data = answer.model_dump(mode='json')
    if answer_data.get('agent_proposal') is None:
        answer_data.pop('agent_proposal', None)
    state = store.begin_answer(uid, item_id, store.fingerprint(answer_data))
    if state['retry']:
        return ReviewAnswerReceipt(
            item_id=item_id, applied=state['applied'], remaining_today=store.remaining_today(uid)
        )
    item = ReviewItemV2.model_validate(state['item'])
    uncertain = answer.not_sure or bool(answer.same_person and answer.same_person.decision == 'not_sure')
    applied = False
    try:
        if item_id.partition(':')[0] != item.kind:
            raise store.ReviewStale('Answer kind does not match stale item')
        if not answer.not_sure and getattr(answer, item.kind, None) is None:
            raise store.ReviewConflict('Answer kind does not match item')
        if store.proposal_is_dream_origin(uid, item_id) and not dream_visible(uid):
            raise store.ReviewConflict('Dream proposals are not available for this account')
        if uncertain:
            # Do not call speaker skip: it permanently marks that source answered.
            # Review stores an evidence version, permitting a new-evidence question.
            pass
        elif item.agent_proposal:
            if not dream_visible(uid):
                raise store.ReviewConflict('Dream proposals are not available for this account')
            from utils.agent_capabilities.tools import answer_proposal

            payload = getattr(answer, 'agent_proposal', None)
            if payload is None:
                raise store.ReviewConflict('Agent proposal answer required')
            applied = answer_proposal(uid, item.agent_proposal, state['source'], payload.decision)
        elif item.speaker:
            prompt = SpeakerTagPrompt.model_validate(state['source'])
            payload = answer.speaker
            if payload is None:
                raise store.ReviewConflict('Speaker answer required')
            choice = (
                SpeakerTagPromptAnswer.me
                if payload.is_me
                else SpeakerTagPromptAnswer.new_person if payload.new_person_name else SpeakerTagPromptAnswer.person
            )
            request = SpeakerTagPromptAnswerRequest(
                prompt_id=prompt.id,
                kind=prompt.kind,
                origin=prompt.origin,
                conversation_id=prompt.conversation_id,
                speaker_id=prompt.speaker_id,
                segment_ids=prompt.segment_ids,
                answer=choice,
                person_id=payload.person_id,
                name=payload.new_person_name,
                suggested_person_id=prompt.suggested_person_id,
            )
            speakers.apply_answer(uid, request, schedule=schedule)
            applied = True
        elif item.task:
            from database.task_intelligence_control import get_task_workflow_control

            generation = get_task_workflow_control(uid).account_generation
            if generation != state['source']['account_generation']:
                raise store.ReviewConflict('Candidate generation changed')
            payload = answer.task
            if payload is None:
                raise store.ReviewConflict('Task answer required')
            if payload.decision == 'accept':
                edits = {
                    key: value
                    for key, value in payload.model_dump(mode='python', exclude_unset=True).items()
                    if key in {'edited_description', 'due_at', 'workstream_id'}
                    and (key != 'edited_description' or value is not None)
                }
                if edits:
                    candidate_service.accept_candidate(
                        uid, item.task.candidate_id, account_generation=generation, review_edits=edits
                    )
                else:
                    candidate_service.accept_candidate(uid, item.task.candidate_id, account_generation=generation)
            else:
                candidate_service.reject_candidate(
                    uid, item.task.candidate_id, reason=payload.dismiss_reason, account_generation=generation
                )
            applied = True
        elif item.same_person and answer.same_person:
            applied = _answer_same_person(uid, item_id, item.same_person, answer.same_person.decision)
        elif item.spelling:
            from utils.entity_pages import save_user_fact

            if answer.spelling is None:
                raise store.ReviewConflict('Spelling answer required')
            value = answer.spelling.value.strip()
            if not value or (not item.spelling.allow_custom and value not in item.spelling.options):
                raise store.ReviewConflict('Spelling is not an allowed option')
            if state['source'].get('spelling_edit'):
                from utils.agent_capabilities.tools import answer_spelling

                applied = answer_spelling(uid, state['source'], value)
            else:
                save_user_fact(
                    uid,
                    f'vocabulary:{item.spelling.term_id}',
                    value,
                    action_id=f'review:{store.safe_id(item_id)}',
                    predicate='vocabulary',
                )
                applied = True
    except store.ReviewNotFound as exc:
        store.release_failed_answer(uid, item_id)
        raise store.ReviewConflict(str(exc)) from exc
    except store.ReviewStale as exc:
        store.finish_answer(uid, item_id, applied=False, uncertain=False, offered_version=state['version'], stale=True)
        raise store.ReviewStale(str(exc)) from exc
    except (
        store.ReviewConflict,
        speakers.TagPromptInvalid,
        candidates.CandidateStoreError,
        TaskLinkValidationError,
    ):
        store.release_failed_answer(uid, item_id)
        raise
    except (
        DestructiveGateTakeover,
        DestructiveOperationInProgress,
        LegalHoldAuthorityUnavailable,
        TranscriptRetirementQueueFull,
    ):
        # The assignment transaction is refused before committing speaker/person changes;
        # release the offered answer so a later retry can apply it.
        store.release_failed_answer(uid, item_id)
        raise
    except LookupError as exc:
        store.release_failed_answer(uid, item_id)
        raise store.ReviewNotFound('Person not found') from exc
    return store.finish_answer(uid, item_id, applied=applied, uncertain=uncertain, offered_version=state['version'])


def _answer_same_person(uid: str, item_id: str, pair: SamePersonItem, decision: str) -> bool:
    left = entity_pages.resolve_entity(uid, pair.left.entity_id)
    right = entity_pages.resolve_entity(uid, pair.right.entity_id)
    if left['type'] != right['type']:
        raise store.ReviewStale('Entity types differ')
    if left['entity_id'] == right['entity_id']:
        if decision == 'yes':
            # The requested identity is already true. Resolve without a second merge.
            return False
        raise store.ReviewStale('People are already the same entity')
    if decision != 'yes':
        return False
    change = ReviewChange(
        change_id=f'review:{store.safe_id(item_id)}',
        kind='other',
        title=f"Merge {left['name']} and {right['name']}",
        reason=pair.reason,
        refs=[
            ChangeRef(type=left['type'], id=left['entity_id'], label=left['name']),
            ChangeRef(type=right['type'], id=right['entity_id'], label=right['name']),
        ],
        created_at=datetime.now(timezone.utc),
    )
    review_changes.merge_review_entities(
        uid,
        change,
        left['entity_id'],
        right['entity_id'],
        edit_key='merge:' + ':'.join(sorted([left['entity_id'], right['entity_id']])),
    )
    return True
