"""Every subcollection the backend opens is declared as exported or left out of the data export."""

import ast
import json
import re
from pathlib import Path

import pytest

from database import review_store
from database.review_changes import AgentEdit
from database.review_exact_undo import journal_fences
from database.review_field_states import read_field_state
from services.users import data_export_registry as registry
from utils import encryption
from utils.other.portability_read import PortabilityReadContext, portability_read_scope

BACKEND = Path(__file__).resolve().parents[2]
SKIP_DIRS = {'.venv', '.openapi-venv', 'node_modules', 'tests', 'testing', 'scripts', '__pycache__'}
# A receiver that is the Firestore client itself names a root collection, which this declaration does not cover.
CLIENT = re.compile(r"(?:^|[._])(?:db|client|database|data_plane)(?:\([^()]*\))?$")


def subcollection_names(sources: dict[str, str]) -> dict[str, str]:
    """Collection name -> one file that opens it below a document. Computed names cannot be read and are skipped."""
    trees = {path: ast.parse(source) for path, source in sources.items()}
    local: dict[str, dict[str, str]] = {}
    everywhere: dict[str, set[str]] = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and isinstance(node.value.value, str):
                        local.setdefault(path, {})[target.id] = node.value.value
                        everywhere.setdefault(target.id, set()).add(node.value.value)
    found: dict[str, str] = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and len(node.args) == 1):
                continue
            if node.func.attr != 'collection' or CLIENT.search(ast.unparse(node.func.value)):
                continue
            argument = node.args[0]
            names: set[str] = set()
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                names = {argument.value}
            elif isinstance(argument, (ast.Name, ast.Attribute)):
                key = argument.id if isinstance(argument, ast.Name) else argument.attr
                value = local.get(path, {}).get(key)
                # An imported constant resolves only when one value in the backend bears its name.
                candidates = {value} if value else everywhere.get(key, set())
                names = candidates if len(candidates) == 1 else set()
            for name in names:
                found.setdefault(name, path)
    return found


def declared_names() -> set[str]:
    return {path.rsplit('/', 1)[-1] for path in registry.USER_COLLECTIONS} | set(registry.NOT_UNDER_USERS)


@pytest.mark.slow
def test_every_subcollection_in_the_backend_is_declared():
    sources = {
        str(path.relative_to(BACKEND)): path.read_text(encoding='utf-8')
        for path in BACKEND.rglob('*.py')
        if not SKIP_DIRS.intersection(path.relative_to(BACKEND).parts) and not path.name.startswith('test_')
    }
    undeclared = {name: path for name, path in subcollection_names(sources).items() if name not in declared_names()}
    assert not undeclared, (
        'Declare each as exported or left out (with the reason) in services/users/data_export_registry.py: '
        f'{undeclared}'
    )


def test_the_scan_sees_a_new_subcollection_named_directly_or_by_constant():
    source = "NEW = 'brand_new_notes'\nuser_ref.collection(NEW)\nuser_ref.collection('brand_new_token_cache')\n"
    names = subcollection_names({'database/x.py': source})
    assert set(names) == {'brand_new_notes', 'brand_new_token_cache'}
    assert not set(names) & declared_names()


def test_token_and_key_stores_are_never_exported():
    for path in ('integrations', 'task_integrations', 'fcm_tokens', 'channel_link_proofs', 'realtime_sessions'):
        assert isinstance(registry.USER_COLLECTIONS[path], str), path


def test_screen_data_is_not_exported():
    for path in ('screen_activity', 'conversations/screen_frames', 'advice', 'focus_sessions'):
        assert isinstance(registry.USER_COLLECTIONS[path], str), path
    summary = {'stats': {'memories_created': 1, 'watching_minutes': 5, 'watching_by_hour': [{'hour': 1}]}}
    usage = {'watching_seconds': 60, 'ptt_turns': 2}
    for path, row, kept in (
        ('daily_summaries', summary, {'stats': {'memories_created': 1}}),
        ('desktop_daily_usage', usage, {'ptt_turns': 2}),
    ):
        entry = registry.WITHHELD.get(path) or registry.USER_COLLECTIONS[path]
        assert isinstance(entry, registry.Export)
        assert registry.decode_row('uid', entry, row) == kept


def test_encrypted_entity_summaries_and_video_transcripts_are_readable():
    video = {'duration_seconds': 3, 'transcript': encryption.encrypt('spoken words', 'uid')}
    for path, stored, readable in (
        ('entity_pages', review_store.encode_doc('uid', {'summary': 'about Ada'}), {'summary': 'about Ada'}),
        ('files', {'video': video}, {'video': {'duration_seconds': 3, 'transcript': 'spoken words'}}),
        ('files', {'name': 'a.pdf', 'video': None}, {'name': 'a.pdf', 'video': None}),
        ('files', {'document_text': encryption.encrypt('typed words', 'uid')}, {'document_text': 'typed words'}),
    ):
        entry = registry.WITHHELD.get(path) or registry.USER_COLLECTIONS[path]
        assert isinstance(entry, registry.Export)
        assert registry.decode_row('uid', entry, stored) == readable


def test_edit_history_is_readable_and_repeats_no_stored_transcript():
    patch = review_store.encode_doc('uid', {'summary': 'about Ada'})
    raw = review_store.encode_doc('uid', {'summary': 'about Bob'})
    edit = AgentEdit(collection='entity_pages', document_id='ada', patch=patch)
    states = {
        'before': {'summary': read_field_state(raw, 'summary')},
        'after': {'summary': {'present': True, 'value': patch['summary']}},
    }
    transcript = {'transcript_segments': {'present': True, 'value': encryption.encrypt('stored words', 'uid')}}
    corrections = [{'segment_index': 0, 'before': 'Ada', 'after': 'Aida'}]
    stored = review_store.encode_doc(
        'uid',
        {
            'edits': [{'collection': 'entity_pages', 'document_id': 'ada', **states}],
            'transcript_overlay': {'corrections': corrections, 'before': transcript, 'after': transcript},
            **journal_fences([edit], [(edit, None, raw)], None),
        },
    )
    entry = registry.WITHHELD['review_changes']

    row = registry.decode_row('uid', entry, stored)

    for journaled in (row['edits'][0], row['reversal_fences'][0]):
        assert journaled['before'] == {'summary': {'present': True, 'value': 'about Bob'}}
        assert journaled['after'] == {'summary': {'present': True, 'value': 'about Ada'}}
    assert row['transcript_overlay'] == {'corrections': corrections, 'before': {}, 'after': {}}
    assert 'review_encrypted_v1' not in json.dumps(row)


def test_a_damaged_nested_value_leaves_no_ciphertext():
    damaged = {'summary': {'present': True, 'value': {'review_encrypted_v1': 'not-decryptable'}}}
    entry = registry.WITHHELD['review_changes']
    stored = {'id': 'c', **review_store.encode_doc('uid', {'edits': [{'before': damaged}]})}
    assert registry.decode_row('uid', entry, stored) == {'id': 'c', '$undecodable': True}


def test_a_damaged_video_transcript_leaves_no_ciphertext():
    entry = registry.USER_COLLECTIONS['files']
    assert isinstance(entry, registry.Export)
    with portability_read_scope(PortabilityReadContext()):
        row = registry.decode_row('uid', entry, {'id': 'f', 'video': {'transcript': 'not-decryptable'}})
    assert row == {'id': 'f', '$undecodable': True}


def test_repair_ledger_is_excluded_from_nested_records():
    assert isinstance(registry.USER_COLLECTIONS['conversations/pipeline_ledger'], str)
