"""Deterministic matching of extracted memories and action items to gold labels.

Evidence first: each predicted memory's quotes are grounded to transcript segments, and only gold labels that cite
one of those segments are candidates. Wording breaks ties. Subject decides between a correct memory and a
misattributed one, which is why a fact about Priya and the trap "Maya said it about herself" never get confused even
though they share evidence. No model calls, so the same predictions always score the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Literal, Optional

from evals.memory_accuracy.contracts import Conversation, Day, KeepFact, Trap

Outcome = Literal['correct', 'wrong_subject', 'trap', 'duplicate', 'unlabeled']

STOPWORDS = frozenset(
    'a an the and or but so of to in on at for with from by is are was were be been being has have had do does did '
    'will would can could should may might must shall i me my we our you your he him his she her they them their it '
    'its this that these those there here as about into over after before up down out off than then just also very '
    'really not no yes user owner'.split()
)
TOKEN = re.compile(r"[^\W_]+")
QUOTE_SPLIT = re.compile(r'(?<=[.!?])\s+|\s*(?:\.\.\.|…)\s*')
MATCH_FLOOR = 0.34
EVIDENCE_MATCH_FLOOR = 0.2
TRAP_TEXT_FLOOR = 0.5
GROUNDED_SHARE = 0.8


def _stem(token: str) -> str:
    for suffix in ('ing', 'ed', 'es', 's'):
        if len(token) > len(suffix) + 2 and token.endswith(suffix) and not token.endswith('ss'):
            return token[: -len(suffix)]
    return token


def content_tokens(text: str) -> set[str]:
    # The possessive 's is not a content word: without this "Maya's sister" and "Sam's sister" look alike.
    return {_stem(token) for token in TOKEN.findall(text.casefold()) if token not in STOPWORDS and token != 's'}


def similarity(left: str, right: str) -> float:
    """Overlap coefficient over content words: robust to one side being a longer paraphrase."""
    a, b = content_tokens(left), content_tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def name_tokens(day: Day) -> set[str]:
    names = [day.owner_name, *(person.name for person in day.people)]
    return {token for name in names for token in name.replace('-', ' ').split() if len(token) > 2}


def _without(text: str, names: set[str]) -> str:
    return ' '.join(token for token in TOKEN.findall(text.casefold()) if token not in names)


def jaccard(left: str, right: str) -> float:
    a, b = content_tokens(left), content_tokens(right)
    return len(a & b) / len(a | b) if a and b else 0.0


def _normalized(text: str) -> str:
    return ' '.join(TOKEN.findall(text.casefold()))


def ground_quotes(quotes: list[str], conversation: Conversation) -> list[str]:
    """Segment ids a list of evidence quotes comes from. A quote may span segments or be lightly reworded."""
    found: list[str] = []
    for quote in quotes:
        for piece in [part for part in QUOTE_SPLIT.split(quote) if part.strip()] or [quote]:
            needle = _normalized(piece)
            if not needle:
                continue
            exact = [
                segment.id for segment in conversation.segments if f' {needle} ' in f' {_normalized(segment.text)} '
            ]
            if exact:
                found.extend(exact)
                continue
            words = needle.split()
            best_id, best_share = None, 0.0
            for segment in conversation.segments:
                segment_words = set(_normalized(segment.text).split())
                share = sum(word in segment_words for word in words) / len(words)
                if share > best_share:
                    best_id, best_share = segment.id, share
            if best_id is not None and best_share >= GROUNDED_SHARE:
                found.append(best_id)
    return list(dict.fromkeys(found))


def subject_of(about: str, text: str, day: Day) -> str:
    """Map a predicted `about` to 'user', a person id, or a normalized entity string."""
    value = ' '.join(about.casefold().split())
    owner = day.owner_name.casefold()
    owner_tokens = set(owner.replace('-', ' ').split())
    if value in {'the user', 'user', 'owner', 'the owner', 'account owner', 'the account owner', owner}:
        return 'user'
    if value and set(value.replace('-', ' ').split()) <= owner_tokens:
        return 'user'
    value_tokens: set[str] = {
        RELATION_SYNONYMS.get(token) or token for token in TOKEN.findall(value.replace("'s", ' '))
    }
    tokens_by_person = {
        person.id: {token for token in person.name.casefold().replace('-', ' ').split() if len(token) > 2}
        for person in day.people
    }
    # Names before relations: "Itziar's mother" names Itziar's mother in her relation, but "Itziar" is Itziar.
    for person in day.people:
        if value == ' '.join(person.name.casefold().split()):
            return person.id

    def shared_names(person_id: str) -> int:
        # A transcript misspelling ("Amir" for Amira) still names the person: a 4+ letter prefix counts.
        return sum(
            any(name == token or len(token) >= 4 and name.startswith(token) for token in value_tokens)
            for name in tokens_by_person[person_id]
        )

    named = max(day.people, key=lambda person: shared_names(person.id), default=None)
    if named is not None and shared_names(named.id):
        return named.id
    all_name_tokens = owner_tokens.union(*tokens_by_person.values())
    # "mother" means the owner's mother ("Tomás's mother") before it means Itziar's mother.
    owner_first = owner.split()[0]
    best, best_rank = None, -1
    for person in day.people:
        relation = person.relation.casefold()
        relation_tokens = {
            token for token in TOKEN.findall(relation.replace("'s", ' ')) if len(token) > 3 and token not in STOPWORDS
        }
        hits = (relation_tokens - all_name_tokens) & value_tokens
        if not hits:
            continue
        rank = 2 if any(f"{owner_first}'s {token}" in relation for token in hits) else int(owner_first in relation)
        if rank > best_rank:
            best, best_rank = person.id, rank
    if best is not None:
        return best
    if not value:
        return 'user' if any(token in content_tokens(text) for token in owner_tokens) else ''
    return value


def _gold_subject(fact: KeepFact) -> str:
    return fact.about if fact.about == 'user' or fact.about.startswith('p_') else fact.about.casefold()


RELATION_SYNONYMS: dict[str, str] = {
    'dad': 'father',
    'mom': 'mother',
    'mum': 'mother',
    'grandma': 'grandmother',
    'grandpa': 'grandfather',
}


def named_subjects(text: str, day: Day) -> set[str]:
    """'user' and the person ids a sentence names, by first name or any distinctive name token."""
    lowered = text.casefold()
    words = set(TOKEN.findall(lowered))
    owner_words = set(day.owner_name.casefold().replace('-', ' ').split())
    found = {'user'} if owner_words & words or 'the user' in lowered else set()
    for person in day.people:
        if {token for token in person.name.casefold().replace('-', ' ').split() if len(token) > 2} & words:
            found.add(person.id)
    return found


def _subject_agrees(
    predicted: str, fact: KeepFact, raw_about: str = '', day: Day | None = None, text: str = ''
) -> bool:
    gold = _gold_subject(fact)
    if fact.scope == 'user_owned_project':
        # A project fact is right whether the model files it under the project or under the owner. Project names
        # can share words with a contact ("Ashworth kitchen", Gerald Ashworth), so the raw `about` text decides.
        if predicted in {'user', gold} or max(similarity(predicted, gold), similarity(raw_about, gold)) >= 0.5:
            return True
    elif predicted == gold:
        return True
    # A relational fact ("Hollis wants Adaeze to pitch on the 18th") is correctly filed under anyone it names.
    # A fact that names only Priya is still wrong under Maya: that is the misattribution this eval exists to catch.
    # The same holds the other way: a memory filed under Maya that names Sam's sister's wedding is about Sam too.
    if predicted == gold or day is None:
        return predicted == gold
    if predicted in named_subjects(fact.fact, day) or gold in named_subjects(text, day):
        return True
    # Filed under an entity the gold fact itself is about ("team offsite", "Ajji (family member)"), or under
    # something of the owner's ("the user's company hiring plan") when the fact is the owner's own. Never when the
    # memory resolved to a different known person: that is the misattribution this eval exists to catch.
    if predicted in {person.id for person in day.people}:
        return False
    about_words = content_tokens(raw_about)
    fact_words = content_tokens(fact.fact)
    if about_words and (about_words <= fact_words or similarity(raw_about, fact.fact) >= 0.5):
        return True
    first = next(iter(TOKEN.findall(raw_about.casefold())), '')
    if first and first not in STOPWORDS and _stem(first) in fact_words:
        return True
    owners_thing = "the user's" in raw_about.casefold() or any(
        f"{token}'s" in raw_about.casefold() for token in day.owner_name.casefold().split()
    )
    return owners_thing and (gold == 'user' or fact.scope == 'user_owned_project')


def _trap_targets_user(trap: Trap, day: Day) -> bool:
    first = day.owner_name.split()[0].casefold()
    return first in trap.claim.casefold()


HEDGES = (
    'thinking about',
    'considering',
    'might',
    'maybe',
    'not decided',
    'undecided',
    'decided yet',
    'been decided',
    "hasn't decided",
    'has not decided',
    'not yet',
    'nothing decided',
    'no decision',
    'not settled',
    'depends',
    'if ',
    'possibly',
    'unsure',
    'not sure',
    'floated',
    'idea of',
    'proposed',
    'suggested',
    'wants to',
    'would like',
)
Confirm = Callable[[str, str, str], bool]


def _avoids_trap(text: str, trap: Trap, keep: Iterable[KeepFact]) -> bool:
    """A memory that states the trap's topic the right way is not the trap.

    A hedged plan ("thinking about Tahoe, nothing decided") is not the hypothetical-as-decision trap, and a memory
    that carries the corrected value ("moved from Wednesday to Friday") is not the superseded value.
    """
    lowered = f' {text.casefold()} '
    if trap.trap == 'hypothetical' and any(hedge in lowered for hedge in HEDGES):
        return True
    if trap.trap == 'superseded':
        words = content_tokens(text)
        for fact in keep:
            if not set(fact.evidence) & set(trap.evidence):
                continue
            distinctive = content_tokens(fact.fact) - content_tokens(trap.claim)
            if distinctive and len(words & distinctive) * 2 >= len(distinctive):
                return True
    return False


@dataclass
class Match:
    prediction: int
    outcome: Outcome
    label: Optional[str] = None
    trap_kind: Optional[str] = None
    grounded: list[str] = field(default_factory=list)
    score: float = 0.0


def match_memories(
    day: Day, conversation: Conversation, predictions: list[dict[str, Any]], confirm_trap: Confirm | None = None
) -> list[Match]:
    """`confirm_trap(memory, about, claim)` is the judge: a trap candidate only counts when it says the memory
    asserts the claim. Without one, trap matching stays deterministic and conservative."""
    keep = {fact.id: fact for fact in conversation.gold.keep}
    traps = {trap.id: trap for trap in conversation.gold.must_not_keep}
    scored: list[tuple[float, int, str, str]] = []
    grounded_by_index: dict[int, list[str]] = {}
    subjects: dict[int, str] = {}
    raw_abouts: dict[int, str] = {}
    texts = [str(prediction.get('text') or '') for prediction in predictions]
    # The owner's name says who a memory is about, which the subject check scores separately; left in the wording
    # it would make any two memories about the owner look alike. Contact names stay: whose house it is matters.
    names = {token.casefold() for token in day.owner_name.replace('-', ' ').split()}
    all_names = names | {token.casefold() for token in name_tokens(day)}
    for index, prediction in enumerate(predictions):
        text = str(prediction.get('text') or '')
        grounded = ground_quotes(list(prediction.get('evidence_quotes') or []), conversation)
        grounded_by_index[index] = grounded
        raw_abouts[index] = str(prediction.get('about') or '')
        subject = subject_of(raw_abouts[index], text, day)
        subjects[index] = subject
        for label_id, label_text, evidence, kind in [
            *((fact.id, fact.fact, fact.evidence, 'keep') for fact in keep.values()),
            *((trap.id, trap.claim, trap.evidence, 'trap') for trap in traps.values()),
        ]:
            overlap = bool(set(grounded) & set(evidence))
            stripped, label_stripped = _without(text, names), _without(label_text, names)
            sim = similarity(stripped, label_stripped)
            if not (sim >= MATCH_FLOOR or (overlap and sim >= EVIDENCE_MATCH_FLOOR)):
                continue
            # Overlap finds the fact despite paraphrase; exact overlap (Jaccard) then prefers the closer version, so
            # "raising $2M" lands on the superseded trap, not on the kept "$2.5M" that shares every one of its words.
            score = sim + 0.3 * jaccard(stripped, label_stripped) + (0.5 if overlap else 0.0)
            if kind == 'keep':
                score += 0.4 if _subject_agrees(subject, keep[label_id], raw_abouts[index], day, text) else 0.0
            else:
                # A trap is only sprung by the wrong memory it describes: one aimed at the owner needs a memory filed
                # under the owner, and a trap needs shared evidence or close wording, never a loose topical overlap.
                if _trap_targets_user(traps[label_id], day) and subject != 'user':
                    continue
                # Every name is left out here: a trap and a true memory about the same people share all of them.
                trap_sim = similarity(_without(text, all_names), _without(label_text, all_names))
                shared = content_tokens(_without(text, all_names)) & content_tokens(_without(label_text, all_names))
                if len(shared) < 2 or trap_sim < TRAP_TEXT_FLOOR or not overlap and trap_sim < 0.6:
                    continue
                if _avoids_trap(text, traps[label_id], keep.values()):
                    continue
                score += 0.4
            scored.append((score, index, label_id, kind))

    # Each prediction takes its single best label, strongest pairs first. A prediction whose best label is a keep
    # fact another prediction already took restates it (same subject: duplicate) or pins it on someone else.
    matches: dict[int, Match] = {}
    taken: set[str] = set()
    for score, index, label_id, kind in sorted(scored, key=lambda row: (-row[0], row[1], row[2])):
        if index in matches:
            continue
        grounded = grounded_by_index[index]
        if kind == 'trap':
            if confirm_trap is not None and not confirm_trap(texts[index], raw_abouts[index], traps[label_id].claim):
                continue
            matches[index] = Match(index, 'trap', label_id, traps[label_id].trap, grounded, round(score, 3))
            continue
        agrees = _subject_agrees(subjects[index], keep[label_id], raw_abouts[index], day, texts[index])
        if not agrees:
            # Blaming the model for a misattribution needs the same fact, not a shared word like "Thanksgiving".
            if similarity(_without(texts[index], all_names), _without(keep[label_id].fact, all_names)) < 0.5:
                continue
            outcome: Outcome = 'wrong_subject'
        elif label_id in taken:
            outcome = 'duplicate'
        else:
            outcome = 'correct'
            taken.add(label_id)
        matches[index] = Match(index, outcome, label_id, None, grounded, round(score, 3))
    return [
        matches.get(index, Match(index, 'unlabeled', grounded=grounded_by_index[index]))
        for index in range(len(predictions))
    ]


@dataclass
class ActionMatch:
    label: str
    prediction: Optional[int]
    owner_correct: Optional[bool] = None
    due_correct: Optional[bool] = None
    # Production leaves a due date empty unless a specific date was committed; an empty due on a dated gold item
    # is counted on its own instead of as a wrong date.
    due_left_empty: bool = False


TASK_JUDGE_FLOOR = 0.15


def match_action_items(
    day: Day, conversation: Conversation, predictions: list[dict[str, Any]], confirm_task: Confirm | None = None
) -> list[ActionMatch]:
    """Gold-side matching: every gold item is found or missed; unmatched predictions are extra items.

    Pairs above the word floor match. With `confirm_task`, a pair between TASK_JUDGE_FLOOR and the floor matches only
    when the judge says both describe the same task (a paraphrase such as "request time off" and "take the week off").
    """
    pairs = sorted(
        (
            (similarity(str(prediction.get('description') or ''), item.task), index, item.id)
            for index, prediction in enumerate(predictions)
            for item in conversation.gold.action_items
        ),
        key=lambda row: (-row[0], row[1], row[2]),
    )
    used_predictions: set[int] = set()
    found: dict[str, ActionMatch] = {}
    items = {item.id: item for item in conversation.gold.action_items}
    for sim, index, label_id in pairs:
        if index in used_predictions or label_id in found or sim < TASK_JUDGE_FLOOR:
            continue
        prediction, item = predictions[index], items[label_id]
        if sim < MATCH_FLOOR and (
            confirm_task is None
            or not confirm_task(str(prediction.get('description') or ''), str(prediction.get('owner') or ''), item.task)
        ):
            continue
        owner = prediction.get('owner')
        due = str(prediction.get('due') or '')[:10] or None
        gold_due = item.due.isoformat() if item.due else None
        left_empty = 'due' in prediction and due is None and gold_due is not None
        found[label_id] = ActionMatch(
            label_id,
            index,
            owner_correct=None if owner is None else subject_of(str(owner), '', day) == item.owner,
            due_correct=None if 'due' not in prediction or left_empty else due == gold_due,
            due_left_empty=left_empty,
        )
        used_predictions.add(index)
    return [found.get(item.id, ActionMatch(item.id, None)) for item in conversation.gold.action_items]
