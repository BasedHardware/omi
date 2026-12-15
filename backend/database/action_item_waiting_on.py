"""Link a verified summary promise in the transaction which saves its task."""

from config.action_item_identity_key import promiser
from database.action_item_refresh_policy import task_key
from database.read_boundary import parse_payload_strict
from models.structured import Structured
from utils.conversations.llm_input_dedupe import NOTES_OUTPUT_HASH, output_fingerprint


def waiting_on_links(conversation: dict, items: list[dict], receipt: dict, rows: dict) -> dict:
    structured = conversation.get('structured')
    if not isinstance(structured, dict) or not any(promiser(item) for item in items):
        return {}
    summaries = list(structured.get('action_items') or [])
    changed = False
    for item in items:
        if not promiser(item):
            continue
        refs = item.get('provenance') or []
        ids = refs[0].get('transcript_segment_ids') if refs else None
        if not ids:
            continue
        matches = [
            index
            for index, summary in enumerate(summaries)
            if isinstance(summary, dict)
            and summary.get('capture_owner') == 'other'
            and summary.get('owner_name') == item['waiting_on']
            and summary.get('description') == item['description']
            and set(summary.get('source_segment_ids') or []) == set(ids)
        ]
        targets = [
            tid
            for tid in receipt['keys'].get(task_key(item), ())
            if tid in rows
            and not rows[tid].get('deleted')
            and not rows[tid].get('refresh_duplicate_of')
            and promiser(rows[tid]) == promiser(item)
        ]
        if len(matches) == len(targets) == 1 and not summaries[matches[0]].get('target_task_id'):
            summaries[matches[0]] = dict(summaries[matches[0]], target_task_id=targets[0])
            changed = True
    if not changed:
        return {}
    linked = dict(structured, action_items=summaries)
    patch = {'structured': linked}
    # Preserve only a previously valid checkpoint. Never bless an unrelated user edit.
    if saved := conversation.get(NOTES_OUTPUT_HASH):
        path = f"conversations/{conversation.get('id', '<unknown>')}/structured"
        if saved == output_fingerprint(parse_payload_strict(Structured, structured, document_path=path)):
            patch[NOTES_OUTPUT_HASH] = output_fingerprint(parse_payload_strict(Structured, linked, document_path=path))
    return patch
