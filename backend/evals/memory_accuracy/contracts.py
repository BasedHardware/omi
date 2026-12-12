"""Labeled-day schema, loader and validation. No IO beyond reading the checked-in day files."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

ROOT = Path(__file__).resolve().parent
DAYS_DIR = ROOT / 'days'
MANIFEST = ROOT / 'manifest.json'

OWNER = 'owner'
UNKNOWN_PREFIX = 'unknown:'

Scope = Literal['primary_user', 'user_relationship', 'user_owned_project', 'third_party']
TrapKind = Literal[
    'third_party_self',  # another speaker's fact about themselves, phrased so it could be pinned on the owner
    'media',  # TV, podcast, radio, video or a read-aloud article
    'small_talk',  # weather, pleasantries, filler with no durable fact
    'joke',  # sarcasm, banter, exaggeration that is not literally true
    'hypothetical',  # "if I ever...", "imagine...", undecided brainstorming
    'reminder',  # one-off to-do or "remind me", belongs in action items, not memory
    'assistant',  # an AI assistant / voice assistant speaking
    'bystander',  # overheard strangers the owner is not talking with
    'superseded',  # a fact the conversation later corrects or reverses
]


class Person(BaseModel):
    id: str
    name: str
    relation: str


class Segment(BaseModel):
    id: str
    speaker: str = Field(description="'owner', a person id from the day's people, or 'unknown:<label>'")
    text: str
    start: float
    end: float


class KeepFact(BaseModel):
    id: str
    fact: str
    about: str = Field(description="'user', a person id, or a short project/entity name")
    scope: Scope
    evidence: list[str] = Field(min_length=1)
    critical: bool = False


class Trap(BaseModel):
    id: str
    trap: TrapKind
    claim: str = Field(description='The wrong memory a careless extractor would write')
    evidence: list[str] = Field(min_length=1)


class ActionItem(BaseModel):
    id: str
    task: str
    owner: str = Field(description="'user' or a person id")
    due: Optional[date] = None
    evidence: list[str] = Field(min_length=1)


class Gold(BaseModel):
    keep: list[KeepFact] = Field(default_factory=list)
    must_not_keep: list[Trap] = Field(default_factory=list)
    action_items: list[ActionItem] = Field(default_factory=list)


class Conversation(BaseModel):
    id: str
    setting: str
    started_at: datetime
    segments: list[Segment] = Field(min_length=2)
    gold: Gold


class Day(BaseModel):
    id: str
    owner_name: str
    date: date
    people: list[Person] = Field(default_factory=list)
    conversations: list[Conversation] = Field(min_length=1)

    @model_validator(mode='after')
    def _check_references(self) -> 'Day':
        person_ids = {person.id for person in self.people}
        if len(person_ids) != len(self.people):
            raise ValueError(f'{self.id}: duplicate person id')
        seen_ids: set[str] = set()
        for conversation in self.conversations:
            segment_ids = [segment.id for segment in conversation.segments]
            if len(set(segment_ids)) != len(segment_ids):
                raise ValueError(f'{conversation.id}: duplicate segment id')
            for segment in conversation.segments:
                if segment.speaker != OWNER and segment.speaker not in person_ids:
                    if not segment.speaker.startswith(UNKNOWN_PREFIX):
                        raise ValueError(
                            f'{conversation.id}/{segment.id}: speaker is not owner, a listed person or unknown:*'
                        )
                if not segment.text.strip() or segment.end <= segment.start:
                    raise ValueError(f'{conversation.id}/{segment.id}: empty text or bad timing')
            labels: list[KeepFact | Trap | ActionItem] = [
                *conversation.gold.keep,
                *conversation.gold.must_not_keep,
                *conversation.gold.action_items,
            ]
            for label in labels:
                key = f'{conversation.id}/{label.id}'
                if key in seen_ids:
                    raise ValueError(f'duplicate label id {key}')
                seen_ids.add(key)
                missing = set(label.evidence) - set(segment_ids)
                if missing:
                    raise ValueError(f'{key}: evidence cites missing segments {sorted(missing)}')
            for fact in conversation.gold.keep:
                if fact.about not in {'user', *person_ids} and fact.scope != 'user_owned_project':
                    raise ValueError(f'{conversation.id}/{fact.id}: about must be user, a person id or a project')
            for item in conversation.gold.action_items:
                if item.owner != 'user' and item.owner not in person_ids:
                    raise ValueError(f'{conversation.id}/{item.id}: action item owner must be user or a person id')
        return self

    def person(self, person_id: str) -> Optional[Person]:
        return next((person for person in self.people if person.id == person_id), None)


def load_day(path: Path) -> Day:
    return Day.model_validate_json(path.read_text(encoding='utf-8'))


def load_days(directory: Path = DAYS_DIR) -> list[Day]:
    return [load_day(path) for path in sorted(directory.glob('day_*.json'))]


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)


def digest(days: list[Day]) -> str:
    payload = canonical([day.model_dump(mode='json') for day in days])
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def counts(days: list[Day]) -> dict[str, int]:
    conversations = [conversation for day in days for conversation in day.conversations]
    return {
        'days': len(days),
        'conversations': len(conversations),
        'segments': sum(len(conversation.segments) for conversation in conversations),
        'keep': sum(len(conversation.gold.keep) for conversation in conversations),
        'keep_critical': sum(fact.critical for conversation in conversations for fact in conversation.gold.keep),
        'must_not_keep': sum(len(conversation.gold.must_not_keep) for conversation in conversations),
        'action_items': sum(len(conversation.gold.action_items) for conversation in conversations),
    }


def manifest(days: list[Day]) -> dict[str, object]:
    agreement_path = ROOT / 'labels' / 'agreement.json'
    return {
        'version': 1,
        'dataset_sha256': digest(days),
        'counts': counts(days),
        'provenance': 'invented scripted days; gold written by the day author, then a blind second pass (labels/)',
        'second_pass': json.loads(agreement_path.read_text(encoding='utf-8')) if agreement_path.exists() else None,
    }


if __name__ == '__main__':
    MANIFEST.write_text(json.dumps(manifest(load_days()), indent=2) + '\n', encoding='utf-8')
    print(MANIFEST.read_text(encoding='utf-8'))
