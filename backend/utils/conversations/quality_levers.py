"""Apply owner grounding to notes and filter personal memory candidates before persistence."""

import json
import logging
import re
from typing import Any, Callable, Iterable

from prometheus_client import Counter

from config.conversations_v3 import memory_hygiene_enabled, owner_perspective_guard_enabled
from database import memories as memories_db
from database.memory_list_index import memory_passes_list_visibility
from utils.conversations import admission, followups_section, quality_text
from utils.conversations.v3 import retitle
from utils.conversations.v3.policy import field, flag
from utils.summary_quality import valid_title
from config.memory_l1_admission import (
    memory_biography_guard_enabled,
    memory_claim_dedupe_enabled,
    memory_l1_judgements_enabled,
    memory_source_guard_enabled,
)
from utils.observability.reasons import MemoryGateReason, ReasonFamily, reason_label

RECENT_MEMORY_LIMIT = 200

logger = logging.getLogger(__name__)

MEMORY_GATE_DROPPED = Counter(
    'omi_memory_gate_dropped_total',
    'Extracted memory candidates dropped before persistence',
    ['reason'],
)


def notes_inputs(conversation: Any) -> dict[str, str]:
    if not owner_perspective_guard_enabled():
        return {}
    segments = list(field(conversation, 'transcript_segments') or ())
    authorized = quality_text.authorized_owner_segments(segments)
    if authorized:
        state = quality_text.OWNER_PRESENT
    elif admission.short_manual_self_note(conversation):
        state = quality_text.OWNER_SELF_NOTE
    else:
        state = quality_text.OWNER_UNIDENTIFIED
    rule = quality_text.notes_owner_rule(state)
    if authorized and len(authorized) < len(segments):
        # The compact transcript can reuse a cluster label across owner and non-owner turns.
        owner_ids = [str(field(s, 'id')) for s in authorized if field(s, 'id')]
        if owner_ids:
            rule += ' Only these transcript segment IDs carry owner speech: ' + ', '.join(owner_ids) + '.'
        else:
            rule += ' Owner turns have no segment IDs. Use neutral phrasing where attribution is ambiguous.'
    extra = followups_section.rules(conversation)
    return {'quality_rules': rule + ' ' + extra if extra else rule}


def synthesized_title(conversation: Any, current: str, proposed: Any, *, overview: str = '') -> str:
    """A specific notes title replaces a placeholder or language-fragment outline title, never a user's title.

    Only the first settling notes can replace a locked title. The proposal must satisfy the existing
    polish policy or be supported by substantial notes that contradict the original title.
    """
    if not owner_perspective_guard_enabled() or not flag(conversation, 'v3_derived'):
        return current
    if str(field(conversation, 'user_title') or '').strip():
        return current
    candidate = valid_title(proposed)
    if not candidate or retitle.stale_title(candidate):
        return current
    if flag(conversation, 'title_locked'):
        if retitle.contradicted(conversation, current, candidate, overview):
            return candidate
        if not retitle.polishes(conversation, current):
            return current
    elif not retitle.stale_title(current):
        return current
    return current if retitle.compound_title(candidate) and not retitle.stale_title(current) else candidate


OWNER_SOURCE_ATTRIBUTIONS = frozenset(('user_spoken', 'user_written'))


def _subject_id(item: Any, fallback: Any = None) -> str:
    raw = field(item, 'subject_entity_id')
    if raw is None or not str(raw).strip():
        raw = fallback
    return str(raw or '').strip()


def _structured_key(item: Any, subject_entity_id: Any = None) -> tuple[str, str, str] | None:
    """Value-aware structured identity for a memory with a predicate and arguments."""
    predicate = str(field(item, 'predicate') or '').strip().casefold()
    if not predicate:
        return None
    subject = _subject_id(item, subject_entity_id)
    arguments = field(item, 'arguments')
    serialized = json.dumps(arguments if isinstance(arguments, dict) else {}, sort_keys=True, default=str)
    return (subject, predicate, serialized)


def _enum_str(value: Any) -> str:
    return str(getattr(value, 'value', value) or '')


def _canonical_item_visible(item: Any, conversation_id: str) -> bool:
    if (
        _enum_str(field(item, 'status')) != 'active'
        or _enum_str(field(item, 'source_state')) != 'active'
        or str(field(item, 'superseded_by') or '').strip()
        or str(field(item, 'canonical_memory_id') or '').strip()
        or field(item, 'visibility') == 'deleted'
    ):
        return False
    promotion = field(item, 'promotion')
    if isinstance(promotion, dict) and (promotion.get('user_review') is False or promotion.get('is_dismissed') is True):
        return False
    evidence = field(item, 'evidence') or ()
    other_conversations = {
        str(field(ev, 'source_id'))
        for ev in evidence
        if field(ev, 'source_type') == 'conversation' and field(ev, 'source_id')
    } - {conversation_id}
    return bool(other_conversations)


# Source guard. A memory is about a person; a candidate that names nobody and prescribes is a spec.
_PERSON_WORDS = frozenset('i me my mine we us our he him his she her hers they them their theirs you your user'.split())
_SPEC = re.compile(r"\b(?:should|must|ought to|needs? (?:to be|more|less|better))\b", re.IGNORECASE)
# Durable identity: residence, origin, tenure, employer, age, marital status.
_IDENTITY = re.compile(
    r"\b(?:lives?|living|lived|resides?|residing|moved to|relocat\w*|based (?:in|out of)|home ?base|hometown|"
    r"grew up|born|is from|comes from|citizen\w*|nationality|years? old|joined|works? (?:at|for)|employed|"
    r"married|divorced|engaged)\b",
    re.IGNORECASE,
)
# More biography: education, vehicle or property, company and personal insurance. "Attended" needs a school or a
# proper name after it, and "owns" an article, so meetings and work ownership are not biography.
_SCHOOL = r"(?:college|university|school|institute|academy)"
_BELONGING = (
    r"(?:car|truck|vehicle|house|home|apartment|condo|company|startup|employer|alma mater|hometown|"
    r"(?:(?:personal|auto|car|health|home) )?insurance)"
)
_BIOGRAPHY = re.compile(
    rf"\battend(?:s|ed)\s+(?:(?-i:[A-Z])|[^.;,]*\b{_SCHOOL}\b)|\bwent to [^.;,]*\b{_SCHOOL}\b|"
    r"\b(?:graduated|studied at|majored in|alma mater|alum(?:nus|na|ni)?)\b|"
    r"\b(?:owns?|drives?) (?:an?|his|her|their|two|three|property)\b|"
    r"\b(?:his|her|their|['’]s) (?:car|truck|vehicle|house|apartment|condo)\b|"
    r"\blegal name\b|\bcompany is\b|\b(?:co-?)?founded\b|\b(?:personal|auto|car) insurance\b",
    re.IGNORECASE,
)
# Joining a meeting is not joining an employer.
_JOINED_EVENT = re.compile(
    r"\bjoined (?:(?:the|a|an|his|her|their|our|this|that|today['’]s) )?(?:[\w-]+ )?"
    r"(?:standup|stand-up|call|meeting|sync|chat|session|conversation|discussion|huddle|zoom)\b",
    re.IGNORECASE,
)
_UNNAMED_COMPANY = re.compile(r"\blegal name of (?:the|our|my|his|her|their) company\b", re.IGNORECASE)
# One segment this long states the fact on its own; a 2-second fragment does not.
IDENTITY_MIN_SECONDS = 3.0

# Claim dedupe. The first clause carries the claim; reporting verbs, function words and numbers do not.
_CLAUSE = re.compile(r"[;,]|\band\b", re.IGNORECASE)
_NEGATIONS = frozenset(('not', 'no', 'never', 'nor', 'cannot', 'without'))
_NUMBER_WORDS = frozenset(
    'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen '
    'eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand half dozen couple few '
    'several first second third'.split()
)
_CLAIM_STOPWORDS = frozenset(
    'a an the of to in on at for from with by as about around approximately roughly nearly almost over under like '
    'just actually really also still currently now is are was were be been being am do does did has have had will '
    'would can could may might that this these those it its he she they his her their him them who which '
    'say says said mention mentions mentioned describe describes described explain explains explained note notes '
    'noted state states stated tell tells told claim claims claimed report reports reported'.split()
)
CLAIM_MIN_COVERAGE = 0.75


def _owner_words(user_name: Any) -> set[str]:
    """The owner's name parts; the "the user" stand-in for an unknown name contributes none."""
    return {w for w in quality_text.tokens(user_name) if len(w) >= 3 and w not in ('the', 'user')}


def _names_a_person(content: Any, user_name: Any) -> bool:
    words = set(quality_text.tokens(content))
    return bool(words & (_PERSON_WORDS | _owner_words(user_name))) or quality_text.refers_to_the_user(content)


def _segment_seconds(segment: Any) -> float | None:
    start, end = field(segment, 'start'), field(segment, 'end')
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
        return float(end) - float(start)
    return None


def _uncorroborated_identity(
    memory: Any, persisted_subject: Any, user_name: Any, evidence_segments: list[Any] | None
) -> bool:
    """An identity fact about the owner whose only evidence is one transcript segment shorter than 3 seconds."""
    content = str(field(memory, 'content') or '')
    if evidence_segments is None or len(evidence_segments) != 1 or not _IDENTITY.search(content):
        return False
    about_owner = (
        persisted_subject == 'user'
        or quality_text.refers_to_the_user(content)
        or bool(set(quality_text.tokens(content)) & _owner_words(user_name))
    )
    seconds = _segment_seconds(evidence_segments[0])
    # A segment without readable timing keeps the previous behavior.
    return about_owner and seconds is not None and seconds < IDENTITY_MIN_SECONDS


def _states_owner_biography(content: str, persisted_subject: Any, user_name: Any) -> bool:
    """A biographical claim whose subject is the owner, not somebody else's claim that mentions them.

    "Jan joined David's company" is about Jan; "David's company is Acme" is about David.
    """
    content = _JOINED_EVENT.sub(' ', content)
    matches = [m for pattern in (_IDENTITY, _BIOGRAPHY) for m in pattern.finditer(content)]
    if not matches:
        return False
    if persisted_subject == 'user' or _UNNAMED_COMPANY.search(content):
        return True
    names = '|'.join(['the user', *(re.escape(word) for word in sorted(_owner_words(user_name)))])
    if re.search(rf"\b(?:{names})['’]s (?:\w+ )?{_BELONGING}\b", content, re.IGNORECASE):
        # "Jan joined David's company" still opens with another subject.
        opening = re.match(rf"\s*(?:{names})\b", content, re.IGNORECASE)
        if opening or re.search(r"\blegal name\b", content, re.IGNORECASE):
            return True
    before = content[: max(m.start() for m in matches)]
    # Neither "David's friend Sam" nor "David Zhang's friend Sam" makes Sam's fact the owner's.
    return bool(re.search(rf"\b(?:{names})\b(?!(?: (?:{names}))?['’]s)", before, re.IGNORECASE))


def _owner_segment(segment: Any) -> bool:
    return field(segment, 'is_user') is True or field(segment, 'speaker_identity_status') == 'user'


def _non_owner_biography(
    memory: Any, persisted_subject: Any, user_name: Any, evidence_segments: list[Any] | None
) -> bool:
    """An owner biographical claim whose only evidence is one segment not recognised as the owner's voice.

    Only this claim is dropped, never the card or its other memories: the owner's voice is often unlabelled (K-063).
    Imported text has no segments, and a claim heard in two or more segments counts as corroborated.
    """
    if not evidence_segments or len(evidence_segments) != 1 or _owner_segment(evidence_segments[0]):
        return False
    return _states_owner_biography(str(field(memory, 'content') or ''), persisted_subject, user_name)


def claim(content: Any) -> tuple[frozenset[str], tuple[str, ...], bool] | None:
    """(content words, numbers, negated) of the first clause, or None when too short to compare."""
    text = re.sub(r"n['’]t\b", ' not', _CLAUSE.split(str(content or ''), maxsplit=1)[0], flags=re.IGNORECASE)
    words = quality_text.tokens(text)
    numbers = tuple(sorted(w for w in words if w.isdigit() or w in _NUMBER_WORDS))
    kept = frozenset(
        w for w in words if w not in _CLAIM_STOPWORDS and w not in _NEGATIONS and w not in numbers and len(w) > 1
    )
    if len(kept) < quality_text.MEMORY_MIN_TOKENS:
        return None
    return kept, numbers, any(w in _NEGATIONS for w in words)


def claim_match(new: Any, old: Any) -> str | None:
    """'duplicate' when the new claim restates the old one, 'conflict' when only the numbers differ, else None.

    The new claim must add no word the old one lacks: a candidate that carries more detail is a new memory.
    """
    if new is None or old is None or new[2] != old[2]:
        return None
    if not new[0] <= old[0] or len(new[0]) / len(old[0]) < CLAIM_MIN_COVERAGE:
        return None
    return 'claim_conflict' if new[1] and old[1] and new[1] != old[1] else 'claim_duplicate'


# "Has not skied for about ten years" and "his last skiing was more than ten years ago" are one claim.
_COUNT = rf"(?P<count>\d+|{'|'.join(sorted(_NUMBER_WORDS))})"
_SPAN = rf"{_COUNT}\s+(?P<unit>year|month|week|winter|summer|season)s?\b"
_ABOUT = r"(?:about|around|roughly|approximately|nearly|almost|over|under|more|less|than|at|least|just|the|last|past)"
_ELAPSED = (
    re.compile(rf"\bnot\s+(?P<verb>[a-z]+)\b(?P<rest>[^.;,]*?)\b(?:for|in)\s+(?:{_ABOUT}\s+){{0,3}}{_SPAN}"),
    re.compile(rf"\blast\s+(?!time\b)(?P<verb>[a-z]+)\b(?P<rest>[^.;,]*?)\b{_SPAN}\s+ago\b"),
    re.compile(rf"\blast time\s+(?:he|she|they|\w+)\s+(?P<verb>[a-z]+)\b(?P<rest>[^.;,]*?)\b{_SPAN}\s+ago\b"),
)
_ELAPSED_FILLER = _CLAIM_STOPWORDS | {'more', 'less', 'than', 'least', 'ago', 'time'}


def elapsed_claim(content: Any) -> tuple[str, frozenset[str], str, str] | None:
    """(activity, its other words, count, unit) of a "last did X N years ago" claim, or None."""
    text = re.sub(r"n['’]t\b", ' not', str(content or '').casefold())
    for pattern in _ELAPSED:
        if match := pattern.search(text):
            rest = frozenset(
                w for w in quality_text.tokens(match['rest']) if w not in _ELAPSED_FILLER and not w.endswith('ly')
            )
            return re.sub(r'(?:ing|ed|s)$', '', match['verb']), rest, match['count'], match['unit']
    return None


def elapsed_match(new: Any, old: Any) -> str | None:
    if new is None or old is None or new[:2] != old[:2]:
        return None
    return 'claim_duplicate' if new[2:] == old[2:] else 'claim_conflict'


class MemoryGate:
    """Drop memory candidates that are not durable facts about a person, or that the owner already has.

    Reads recent personal memories once, only for candidates eligible for duplicate comparison.
    """

    def __init__(
        self,
        uid: str,
        conversation_id: str,
        db_client: Any,
        *,
        canonical_reader: Callable[..., Iterable[Any]] | None = None,
    ):
        self.uid = uid
        self.conversation_id = conversation_id
        self.db_client = db_client
        self.canonical_reader = canonical_reader
        self.enabled = memory_hygiene_enabled()
        self.source_guard = memory_source_guard_enabled()
        self.claim_dedupe = memory_claim_dedupe_enabled()
        self.biography_guard = memory_biography_guard_enabled()
        self.judged = memory_l1_judgements_enabled()
        self.text_pool: set[tuple[str, str]] | None = None
        self.structured_pool: set[tuple[str, str, str]] | None = None
        self.claim_pool: list[tuple[str, tuple[frozenset[str], tuple[str, ...], bool]]] = []
        self.elapsed_pool: list[tuple[str, tuple[str, frozenset[str], str, str]]] = []

    def _index_claims(self, content: Any, subject: str) -> None:
        if (parsed := claim(content)) is not None:
            self.claim_pool.append((subject, parsed))
        if self.biography_guard and (elapsed := elapsed_claim(content)) is not None:
            self.elapsed_pool.append((subject, elapsed))

    def _index_pool_item(self, item: Any) -> None:
        assert self.text_pool is not None and self.structured_pool is not None
        skey = _structured_key(item)
        if skey is not None:
            self.structured_pool.add(skey)
            return
        if self.claim_dedupe:
            self._index_claims(field(item, 'content'), _subject_id(item))
        other = quality_text.normalized_text(field(item, 'content'))
        if len(other.split()) >= quality_text.MEMORY_MIN_TOKENS:
            self.text_pool.add((_subject_id(item), other))

    def _load_pool(self) -> None:
        if self.text_pool is not None:
            return
        self.text_pool = set()
        self.structured_pool = set()
        if self.db_client is not None and self.canonical_reader is not None:
            for item in self.canonical_reader(self.uid, db_client=self.db_client, limit=RECENT_MEMORY_LIMIT):
                if _canonical_item_visible(item, self.conversation_id):
                    self._index_pool_item(item)
        # Include legacy rows during migration compatibility, one created_at-descending page.
        for row in memories_db.get_non_filtered_memories(
            self.uid, limit=RECENT_MEMORY_LIMIT, firestore_client=self.db_client
        ):
            source = row.get('conversation_id') or (
                row.get('source_id') if row.get('source_type') in (None, 'conversation') else None
            )
            if (
                not source
                or source == self.conversation_id
                or not memory_passes_list_visibility(row, include_invalidated=False)
            ):
                continue
            self._index_pool_item(row)

    def _hygiene_reason(self, memory: Any, persisted_subject: Any, subject_entity_id: Any) -> str | None:
        capture_attr = field(field(memory, 'capture_context'), 'attribution')
        owner_sourced = capture_attr in OWNER_SOURCE_ATTRIBUTIONS or quality_text.refers_to_the_user(
            field(memory, 'content')
        )
        if not owner_sourced and 'third_party' in (
            persisted_subject,
            field(memory, 'subject_attribution'),
            capture_attr,
        ):
            return 'third_party'
        skey = _structured_key(memory, subject_entity_id=subject_entity_id)
        if skey is not None:
            self._load_pool()
            assert self.structured_pool is not None
            return 'duplicate' if skey in self.structured_pool else None
        norm = quality_text.normalized_text(field(memory, 'content'))
        if len(norm.split()) < quality_text.MEMORY_MIN_TOKENS:
            return None
        self._load_pool()
        assert self.text_pool is not None
        return 'duplicate' if (_subject_id(memory, subject_entity_id), norm) in self.text_pool else None

    def _reason(
        self,
        memory: Any,
        persisted_subject: Any,
        subject_entity_id: Any,
        user_name: Any,
        evidence_segments: list[Any] | None,
        support: str | None = None,
    ) -> str | None:
        content = field(memory, 'content')
        # With judgements on, the extraction call decides what the words support; no wording rule runs here.
        # An absent judgement (imported text) keeps the candidate.
        if self.judged and support in ('not_literal', 'unclear'):
            return 'unsupported_evidence'
        if self.source_guard and not self.judged:
            if _SPEC.search(str(content or '')) and not _names_a_person(content, user_name):
                return 'spec'
            if _uncorroborated_identity(memory, persisted_subject, user_name, evidence_segments):
                return 'uncorroborated_identity'
        if (
            self.biography_guard
            and not self.judged
            and _non_owner_biography(memory, persisted_subject, user_name, evidence_segments)
        ):
            return 'non_owner_biography'
        if self.enabled and (reason := self._hygiene_reason(memory, persisted_subject, subject_entity_id)):
            return reason
        # A structured memory is compared by its value only: a changed argument is never a duplicate.
        if not self._claim_eligible(memory, subject_entity_id):
            return None
        subject = _subject_id(memory, subject_entity_id)
        if (parsed := claim(content)) is not None:
            self._load_pool()
            for existing_subject, existing in self.claim_pool:
                if existing_subject == subject and (reason := claim_match(parsed, existing)):
                    return reason
        if self.biography_guard and (elapsed := elapsed_claim(content)) is not None:
            self._load_pool()
            for existing_subject, existing_elapsed in self.elapsed_pool:
                if existing_subject == subject and (reason := elapsed_match(elapsed, existing_elapsed)):
                    return reason
        return None

    def drop(
        self,
        memory: Any,
        persisted_subject: Any,
        subject_entity_id: Any = None,
        *,
        user_name: Any = None,
        evidence_segments: list[Any] | None = None,
        support: str | None = None,
    ) -> bool:
        """Whether to drop this candidate. ``evidence_segments`` are its quote-matched transcript segments,
        None for a source without quotes (imported text), which the identity check then leaves alone."""
        reason = self._reason(memory, persisted_subject, subject_entity_id, user_name, evidence_segments, support)
        if reason is not None:
            MEMORY_GATE_DROPPED.labels(reason=reason_label(ReasonFamily.MEMORY_GATE, reason, MemoryGateReason)).inc()
            logger.info('event=memory_gate_dropped reason=%s conversation_id=%s', reason, self.conversation_id)
            return True
        # A kept candidate joins the pool so a later sibling in the same batch cannot restate it.
        if self.enabled and self.text_pool is not None and self.structured_pool is not None:
            skey = _structured_key(memory, subject_entity_id=subject_entity_id)
            if skey is not None:
                self.structured_pool.add(skey)
            else:
                norm = quality_text.normalized_text(field(memory, 'content'))
                if len(norm.split()) >= quality_text.MEMORY_MIN_TOKENS:
                    self.text_pool.add((_subject_id(memory, subject_entity_id), norm))
        if self._claim_eligible(memory, subject_entity_id):
            self._index_claims(field(memory, 'content'), _subject_id(memory, subject_entity_id))
        return False

    def _claim_eligible(self, memory: Any, subject_entity_id: Any) -> bool:
        return self.claim_dedupe and _structured_key(memory, subject_entity_id=subject_entity_id) is None
