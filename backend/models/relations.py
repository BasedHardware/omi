"""Labelled relation links between people, in the owner's own words.

A link reads "``a`` is ``b``'s <relation>": a=Priya, b=you, relation="wife".
There is one link per ordered pair, so a second label for the same pair
replaces the first. ``kind`` is only the structural role used to place people
on a tree (parent = a is b's parent). Endpoints are entity ids:
``person:{people id}`` or ``user`` for the owner (``database.entities.USER_ENTITY_ID``).
"""

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RELATION_WORDS_MAX = 80
RelationKind = Literal[
    'parent', 'child', 'partner', 'sibling', 'grandparent', 'grandchild', 'in_law', 'friend', 'colleague', 'other'
]
RelationState = Literal['confirmed', 'proposed', 'rejected']


def clean_relation_words(value: str) -> str:
    text = ' '.join(value.split())
    if not text:
        raise ValueError('Relation must not be blank')
    if len(text) > RELATION_WORDS_MAX:
        raise ValueError(f'Relation is longer than {RELATION_WORDS_MAX} characters')
    return text


def normalized_relation_words(value: str) -> str:
    """Comparison form for rejections: case and spacing never make a new relation."""
    return ' '.join(value.split()).casefold()


RelationWords = Annotated[
    str,
    Field(min_length=1, max_length=RELATION_WORDS_MAX, description="The owner's or the source's own words."),
]


class RelationLink(BaseModel):
    """Stored row of ``users/{uid}/person_relations/{link_id}``."""

    a: str
    b: str
    relation: str
    kind: RelationKind
    state: RelationState
    # The owner's own link, or the owner's yes/no. Nothing automatic changes
    # such a link again, except to add sources.
    decided_by_user: bool = False
    guess: Optional[str] = None
    sources: list[str] = Field(default_factory=list)
    updated_at: datetime


class RelationRejection(BaseModel):
    """Stored row of ``users/{uid}/person_relation_rejections/{id}``, one per "no"."""

    a: str
    b: str
    kind: RelationKind
    relation: str
    at: datetime


def _name(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    name = ' '.join(value.split())
    if not name:
        raise ValueError('Person name must not be blank')
    return name


class RelationCreate(BaseModel):
    """The owner's own link. Each side is an entity id, or a name for a placeholder person."""

    model_config = ConfigDict(extra='forbid')
    a: Optional[str] = Field(default=None, min_length=1, max_length=128)
    a_name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    b: Optional[str] = Field(default=None, min_length=1, max_length=128)
    b_name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    relation: RelationWords
    kind: RelationKind

    @field_validator('a_name', 'b_name')
    @classmethod
    def clean_names(cls, value: Optional[str]) -> Optional[str]:
        return _name(value)

    @field_validator('relation')
    @classmethod
    def clean_relation(cls, value: str) -> str:
        return clean_relation_words(value)

    @model_validator(mode='after')
    def one_value_per_side(self):
        if (self.a is None) == (self.a_name is None) or (self.b is None) == (self.b_name is None):
            raise ValueError('Supply exactly one of a or a_name, and one of b or b_name')
        if self.a is not None and self.a == self.b:
            raise ValueError('A relation needs two different people')
        return self


class RelationEndpoint(BaseModel):
    entity_id: str
    name: str
    is_placeholder: bool = False


class RelationResponse(BaseModel):
    link_id: str
    a: RelationEndpoint
    b: RelationEndpoint
    relation: str
    kind: RelationKind
    state: RelationState
    decided_by_user: bool
    guess: Optional[str] = None
    sources: list[str] = Field(default_factory=list)
    updated_at: datetime


class RelationsResponse(BaseModel):
    relations: list[RelationResponse] = Field(default_factory=list)
