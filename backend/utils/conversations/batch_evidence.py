"""Speaker evidence returned by both batch loaders."""

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class BatchEvidence:
    vectors: dict
    seconds: dict
    validate: Callable[[], None]
    attempted: int = 0
    successful: int = 0
    cache_hits: int = 0
    word_seconds: dict = field(default_factory=dict)
