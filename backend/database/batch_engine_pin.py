"""Read the batch engine fence from an existing owner transaction snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Engine = Literal['python', 'to_go', 'go', 'to_python']


@dataclass(frozen=True)
class EnginePin:
    engine: Engine = 'python'
    epoch: int = 0

    @property
    def admits_go(self) -> bool:
        return self.engine in ('to_go', 'go')

    @property
    def merges_python(self) -> bool:
        # to_go drains Python. Go drains during to_python until the reverse seal.
        return self.engine in ('python', 'to_go')


class InvalidEnginePin(ValueError):
    """An explicit but malformed fence cannot authorize either writer."""


class GoAdmissionRequired(RuntimeError):
    """The Python transaction must roll back before dispatching to Go."""

    def __init__(self, pin: EnginePin):
        super().__init__('owner admission belongs to Go')
        self.pin = pin


def read_pin(owner: Mapping) -> EnginePin:
    if 'batch_engine' not in owner and 'batch_engine_epoch' not in owner:
        return EnginePin()
    engine, epoch = owner.get('batch_engine'), owner.get('batch_engine_epoch')
    if engine not in ('python', 'to_go', 'go', 'to_python') or type(epoch) is not int or not 0 < epoch < 2**63:
        raise InvalidEnginePin('invalid batch engine fence')
    return EnginePin(engine, epoch)


def require_python_admission(owner: Mapping) -> None:
    pin = read_pin(owner)
    if pin.admits_go:
        raise GoAdmissionRequired(pin)


def pin_fields(owner: Mapping) -> dict:
    """Preserve the stored fence verbatim, even if it cannot authorize work."""
    return {key: owner[key] for key in ('batch_engine', 'batch_engine_epoch') if key in owner}
