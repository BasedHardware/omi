"""Privacy gate and epoch-scoped k-anonymous developer patterns, without uid."""

import hashlib
import hmac
import json
import logging
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from google.cloud import firestore

from database._client import get_firestore_client
from database.account_deletion_marker import account_deletion_blocks_user_work
from models.dream_agent import Feedback
from utils.agent_capabilities.guards import feedback_rejection

logger = logging.getLogger(__name__)

_FIRST_WEEK = date(2026, 10, 5)  # the collection did not exist before this ISO week
_IN_LIMIT = 30  # Firestore's cap on values in one `in` filter


def words(text):
    return re.findall(r'\w+', unicodedata.normalize('NFC', text).casefold())


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


# Looser gate (David 2026-10-28): verbatim input must span this many words, an
# input string must be at least WHOLE_STRING_WORDS long to block on its own, and
# only multi-word capitalized runs (plus explicit vocabulary terms) count as names.
OVERLAP_WORDS = 8
WHOLE_STRING_WORDS = 4
# Whole-input and name checks run per sentence, so a copied sentence inside a
# long field still blocks and a name run never spans a sentence boundary.
SENTENCE = re.compile(r'[.!?;:。！？；：\n]+')


def segments(text):
    return [part for part in SENTENCE.split(unicodedata.normalize('NFC', text)) if part.strip()]


def uncased(text):
    # Scripts without case or spaces (CJK, Thai...) make one "word" of a whole run; any copied run is content.
    return any(char.isalpha() and char.lower() == char.upper() for char in text)


def _name_terms(inputs, vocabulary):
    """Explicit vocabulary terms and adjacent capitalized runs of two or more words."""
    names = set()

    def add_name(value):
        tokens = words(value)
        if tokens:
            names.add(tuple(tokens))

    for term in vocabulary:
        if isinstance(term, str):
            add_name(term)
            continue
        if isinstance(term, dict):
            aliases = term.get('aliases') or []
            for name in [term.get('spelling', ''), *aliases]:
                if isinstance(name, str):
                    add_name(name)

    token_pattern = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)

    def add_runs(run):
        # Every contiguous sub-run of two or more capitalized words is a possible name.
        for start in range(len(run)):
            for end in range(start + 2, len(run) + 1):
                names.add(tuple(run[start:end]))

    for text in strings(inputs):
        for sentence in segments(text):
            run = []
            for token in token_pattern.findall(sentence):
                normalized = words(token)
                if token.casefold().endswith(("'s", '’s')):
                    normalized = words(token[:-2])
                if token[:1].isupper() and normalized:
                    run.extend(normalized)
                else:
                    add_runs(run)
                    run = []
            add_runs(run)
    return names


def validate(report: Feedback, inputs, vocabulary, *, uid='') -> None:
    reason = feedback_rejection(report, full=getattr(inputs, 'context_mode', 'bounded') == 'full')
    if reason:
        raise ValueError(reason)
    text = report.reproduction
    output = words(text)
    # References and storage IDs are private even when too short for the n-gram gate.
    identifiers = set()

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if '/' in str(key):
                    identifiers.update((str(key), str(key).rsplit('/', 1)[-1]))
                if (key == 'id' or str(key).endswith('_id')) and isinstance(item, str):
                    identifiers.add(item)
                collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)

    collect(inputs)
    if uid:
        identifiers.add(uid)
    for identifier in identifiers:
        needle = words(identifier)
        if needle and any(output[i : i + len(needle)] == needle for i in range(len(output) - len(needle) + 1)):
            raise ValueError('feedback_record_reference')
    # Reject short quoted input too, across scripts and Unicode normalization forms.
    source_texts = list(strings(inputs))
    source_words = [words(source) for source in source_texts]
    for quoted in re.findall(r'["“«「‘\'](.*?)["”»」’\']', text, flags=re.DOTALL):
        needle = words(quoted)
        literal = unicodedata.normalize('NFC', quoted).casefold().strip()
        if needle and (
            any(literal in unicodedata.normalize('NFC', source).casefold() for source in source_texts)
            or any(
                any(source[i : i + len(needle)] == needle for i in range(len(source) - len(needle) + 1))
                for source in source_words
            )
        ):
            raise ValueError('feedback_input_overlap')
    for source_text in source_texts:
        for sentence in segments(source_text):
            needle = words(sentence)
            # Short cased labels ('completed', 'memory') are vocabulary, not owner content.
            if not needle or (len(needle) < WHOLE_STRING_WORDS and not uncased(sentence)):
                continue
            if any(output[i : i + len(needle)] == needle for i in range(len(output) - len(needle) + 1)):
                raise ValueError('feedback_input_overlap')
    span = OVERLAP_WORDS
    grams = {tuple(output[i : i + span]) for i in range(max(0, len(output) - span + 1))}
    # Also check across field boundaries: concatenation cannot evade the gate.
    source = words(' '.join(source_texts))
    if any(tuple(source[i : i + span]) in grams for i in range(max(0, len(source) - span + 1))):
        raise ValueError('feedback_input_overlap')
    names = _name_terms(inputs, vocabulary)
    if uid:
        names.add(tuple(words(uid)))
    for needle in names:
        if needle and any(output[i : i + len(needle)] == list(needle) for i in range(len(output) - len(needle) + 1)):
            raise ValueError('feedback_vocabulary_overlap')


def _distinct(secret: str, epoch: str, uid: str) -> str:
    return hmac.new(secret.encode(), f'{epoch}:{uid}'.encode(), hashlib.sha256).hexdigest()


def erase(uid: str, firestore_client, *, now=None) -> None:
    """Delete an account's rows. They carry only a weekly HMAC, so recompute it for every week since launch."""
    secret = os.getenv('DREAM_AGENT_FEEDBACK_SALT', '')
    if len(secret) < 32:
        # Do not block the account wipe on this: the rows hold no account id and are unreadable without the salt.
        logger.error('event=dream_feedback_erase_skipped reason=salt_unconfigured')
        return
    week, last = _FIRST_WEEK, (now or datetime.now(timezone.utc)).date()
    hashes = []
    while week <= last:
        hashes.append(_distinct(secret, week.strftime('%G-W%V'), uid))
        week += timedelta(weeks=1)
    for start in range(0, len(hashes), _IN_LIMIT):
        query = (
            firestore_client.collection('dream_feedback')
            .where(filter=firestore.FieldFilter('distinct', 'in', hashes[start : start + _IN_LIMIT]))
            .select([])
            .limit(400)
        )
        while page := list(query.stream()):
            batch = firestore_client.batch()
            for row in page:
                batch.delete(row.reference)
            batch.commit()


def store(uid, report: Feedback, inputs, vocabulary, *, now=None, firestore_client=None):
    validate(report, inputs, vocabulary, uid=uid)
    secret = os.getenv('DREAM_AGENT_FEEDBACK_SALT', '')
    if len(secret) < 32:
        raise ValueError('feedback_salt_unconfigured')
    now = now or datetime.now(timezone.utc)
    epoch = now.strftime('%G-W%V')
    distinct = _distinct(secret, epoch, uid)
    pattern = hashlib.sha256(json.dumps([report.component, report.failure_class, report.severity]).encode()).hexdigest()
    database = firestore_client if firestore_client is not None else get_firestore_client()
    # A pass admitted before a deletion can report after the wipe has run; read the marker fresh.
    if account_deletion_blocks_user_work(uid, fresh=True):
        raise ValueError('feedback_account_deleting')
    # uid never appears in the document path or stored payload.
    database.collection('dream_feedback').document(str(uuid4())).set(
        {
            'epoch': epoch,
            'distinct': distinct,
            'pattern': pattern,
            'created_at': now,
            **report.model_dump(),
        }
    )


def aggregate(rows, *, k=20):
    groups = {}
    for row in rows:
        key = (row['epoch'], row['pattern'])
        group = groups.setdefault(key, {'users': set(), 'reports': []})
        group['users'].add(row['distinct'])
        group['reports'].append(row)
    result = []
    for (epoch, _), group in groups.items():
        if len(group['users']) < max(2, k):
            continue
        reports = group['reports']
        result.append(
            {
                'epoch': epoch,
                'component': reports[0]['component'],
                'failure_class': reports[0]['failure_class'],
                'severity': reports[0]['severity'],
                'distinct_users': len(group['users']),
                'count': sum(r['count'] for r in reports),
                'mean_latency_ms': sum(r['latency_ms'] for r in reports) / len(reports),
                'mean_error_rate': sum(r['error_rate'] for r in reports) / len(reports),
            }
        )
    return result


def read_patterns(*, k=20, firestore_client=None):
    database = firestore_client if firestore_client is not None else get_firestore_client()
    # Bound reads to the current rotation epoch, avoiding cross-epoch double counting.
    epoch = datetime.now(timezone.utc).strftime('%G-W%V')
    rows = (
        database.collection('dream_feedback')
        .where(filter=firestore.FieldFilter('epoch', '==', epoch))
        .limit(10000)
        .stream()
    )
    return aggregate([row.to_dict() for row in rows], k=k)
