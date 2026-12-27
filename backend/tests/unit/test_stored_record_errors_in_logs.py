"""A stored record that can't be read is named in the log by its fields, never by what it says."""

import ast
import logging
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from utils.conversations.factory import deserialize_conversations
from utils.log_sanitizer import describe_error

SAID = 'my sister is moving out on Friday'
BACKEND = Path(__file__).resolve().parents[2]
FOLDERS = ('database', 'routers', 'services', 'utils')
PARTS = 10


def _refused(model, **fields) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        model(**fields)
    return caught.value


class _Segment(BaseModel):
    text: str
    start: float


class _Note(BaseModel):
    segments: list[_Segment]


def test_a_validation_error_keeps_the_field_and_drops_the_words():
    error = _refused(_Note, segments=[{'text': {'said': SAID}, 'start': 0}, SAID])
    assert SAID in str(error)

    described = describe_error(error)

    assert SAID not in described and 'sister' not in described
    assert 'segments' in described and 'text' in described and 'string_type' in described


def test_another_error_keeps_its_type_and_a_message_without_addresses():
    assert describe_error(KeyError('created_at')) == "KeyError: 'created_at'"
    assert 'john.doe@' not in describe_error(RuntimeError('no route to john.doe@example.com'))


def test_an_error_that_carries_a_list_of_errors_is_not_taken_for_a_validation_error():
    class Refused(Exception):
        errors = ['x']

    assert describe_error(Refused('quota')) == 'Refused: quota'


def test_a_broken_conversation_is_skipped_without_its_words_in_the_log(caplog):
    broken = {'id': 'c1', 'created_at': SAID, 'structured': SAID, 'transcript_segments': [SAID]}

    with caplog.at_level(logging.DEBUG):
        assert deserialize_conversations([broken]) == []

    assert 'Skipping malformed conversation record' in caplog.text and 'structured' in caplog.text
    assert 'sister' not in caplog.text


def _raw_error_logs(path: Path) -> list[int]:
    """Lines that log the caught error itself right after building a model from a stored record."""
    found = []
    source = path.read_text()
    if 'logger.' not in source or not any(
        sign in source for sign in ('**', 'model_validate', 'deserialize_conversation')
    ):
        return found
    for block in ast.walk(ast.parse(source)):
        if not isinstance(block, ast.Try) or not any(_builds_a_model(step) for step in block.body):
            continue
        for handler in block.handlers:
            for call in ast.walk(handler):
                if isinstance(call, ast.Call) and _name(getattr(call.func, 'value', None)) == 'logger':
                    if any(_shows(argument, handler.name) for argument in call.args):
                        found.append(call.lineno)
    return found


def _name(node: ast.AST | None) -> str:
    return getattr(node, 'attr', None) or getattr(node, 'id', None) or ''


def _builds_a_model(step: ast.stmt) -> bool:
    for call in (node for node in ast.walk(step) if isinstance(node, ast.Call)):
        name = _name(call.func)
        if name in ('model_validate', 'deserialize_conversation'):
            return True
        if name[:1].isupper() and any(keyword.arg is None for keyword in call.keywords):
            return True
    return False


def _shows(node: ast.AST, name: str | None) -> bool:
    if isinstance(node, (ast.Name, ast.FormattedValue)) or ast.unparse(node) == f'str({name})':
        value = node.value if isinstance(node, ast.FormattedValue) else node
        return ast.unparse(value) in (name, f'str({name})')
    return isinstance(node, ast.JoinedStr) and any(_shows(part, name) for part in node.values)


@pytest.mark.parametrize('part', range(PARTS))
def test_no_reader_logs_the_error_of_a_stored_record_as_it_is(part):
    readers = sorted(path for folder in FOLDERS for path in (BACKEND / folder).rglob('*.py'))
    raw = {str(path.relative_to(BACKEND)): lines for path in readers[part::PARTS] if (lines := _raw_error_logs(path))}
    assert raw == {}


def test_the_scan_sees_each_way_to_log_the_error(tmp_path):
    body = '''
try:
    row = Person(**stored)
except Exception as e:
    logger.warning(f"skip {row_id}: {e}")
    logger.warning("skip %s", e)
    logger.warning(f"skip {str(e)}")
    logger.warning("skip %s", type(e).__name__)
    logger.warning(f"skip {describe_error(e)}")
'''
    source = tmp_path / 'reader.py'
    source.write_text(body)
    assert _raw_error_logs(source) == [5, 6, 7]
