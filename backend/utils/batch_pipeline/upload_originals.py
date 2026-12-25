"""Links the phone's stored original uploads to the conversations that hold their speech.

An upload is stored before its conversations are known, so its files name none, or only the one the phone asked for
or whose recording it belongs to.
One upload can feed several conversations. A link to the first alone would let its deletion erase what the others
still need, so the link waits until the whole upload is finished, or is about to be purged.

A file whose conversations are not known exactly stays as it is, and is counted.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
import functools
import logging
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import (
    audio_purge,
    batch_pipeline_purge,
    conversation_merge_jobs,
    conversation_tombstones,
    session_audio_purge_jobs,
)
from utils.other import storage

logger = logging.getLogger(__name__)


def _outputs(result: dict[str, Any]) -> set[str]:
    """The conversations that one unit's parts went to, deleted ones included."""
    receipts = list((result.get('projection_parts') or {}).values()) or [result.get('projection') or {}]
    outputs = [output for receipt in receipts for output in (receipt.get('size_rollover_outputs') or [receipt])]
    found = {row.get(key) for row in outputs for key in ('conversation_id', 'deleted_conversation_id')}
    return {cid for cid in found if cid}


def follow(uid: str, paths: Collection[str], conversation_ids: Collection[str]) -> None:
    """Catch up with a conversation that a person deleted or merged before its link was there to be found."""
    for cid in sorted(conversation_ids):
        if conversation_tombstones.deleted_by_owner(uid, cid):
            session_audio_purge_jobs.owe(uid, cid)
        elif target := conversation_merge_jobs.merge_target(uid, cid):
            link(uid, paths, {target})


def link(uid: str, paths: Collection[str], conversation_ids: set[str]) -> None:
    """Add these conversations, or those they were merged into, to the links of these files. Safe to repeat."""

    @functools.cache
    def holder(cid: str) -> str:
        # A merge leaves its source no row and no marker, so nobody could ever delete what is linked to it.
        target = conversation_merge_jobs.merge_target(uid, cid)
        return holder(target) if target else cid

    bucket = storage.get_private_cloud_sync_bucket()
    gate = functools.partial(storage.owner_storage_write_gate, uid, bucket)
    try:
        audio_purge.link_originals(bucket, uid, paths, conversation_ids, holder=holder, write_gate=gate)
    except (GoogleAPICallError, RetryError) as error:
        # What it says names the file, so only its type goes on.
        raise RuntimeError(f'original uploads not linked: {type(error).__name__}') from None
    follow(uid, paths, conversation_ids)


def link_finished(store: Any, binding: Any, result: dict[str, Any]) -> None:
    """Link the files of an upload whose every unit is placed. Call before its rows retire, so a failure repeats."""
    if binding.native_record:
        return  # A live recording. Its row lists no such files.
    intake = store.ref('intakes', binding.job_id).get().to_dict() or {}
    paths = intake.get('raw_capture_paths')
    if not paths:
        return
    used = {*(result.get('new_memories') or ()), *(result.get('updated_memories') or ())}
    if not used:
        for segment_id in binding.segment_ids:
            used |= _outputs(store.ref('results', segment_id).get().to_dict() or {})
    link(binding.owner_id, paths, used | set(intake.get(batch_pipeline_purge.INTAKE_ORIGINALS_USED_BY) or ()))


def link_refused(store: Any, binding: Any) -> None:
    """Link the files of an upload whose finish was refused although every unit is placed. The refusal stands.

    A merge can remove a conversation that one unit went to while another unit still waited. The finish does not
    accept that, so ``link_finished`` never runs for this upload. The refused step repeats, and so does this.
    """
    try:
        if not binding.native_record and all(
            (store.ref('results', segment_id).get().to_dict() or {}).get('projection_state') == 'ready'
            for segment_id in binding.segment_ids
        ):
            link_finished(store, binding, {})
    except Exception as error:
        logger.warning('event=batch_projection action=link_refused exception_type=%s', type(error).__name__)


def _unit(client: Any, namespace: str, segment_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    job, result = (
        client.collection(f'{namespace}_{table}').document(segment_id).get().to_dict() or {}
        for table in ('jobs', 'results')
    )
    return job, result


def _used(unit: tuple[dict[str, Any], dict[str, Any]], deleted: Collection[str]) -> set[str]:
    """The conversations of one purged unit. The purge takes a unit even before its speech is placed."""
    job, result = unit
    placed = {**job, 'projection': result.get('projection')}
    return {cid for cid in deleted if batch_pipeline_purge.row_belongs(placed, cid)} | _outputs(result)


def link_before_purge(
    client: Any,
    namespace: str,
    uid: str,
    intake: dict[str, Any],
    deleted: Collection[str],
    *,
    units: Mapping[str, tuple[dict[str, Any], dict[str, Any]]] | None = None,
) -> None:
    """Link the files of an unfinished upload, before the purge of ``deleted`` removes the only row that lists them.

    ``units``: the job and the result of units whose rows this purge has removed already.
    """
    paths = intake.get('raw_capture_paths')
    if not paths:
        return
    used = set(intake.get(batch_pipeline_purge.INTAKE_ORIGINALS_USED_BY) or ())
    for segment_id in intake.get('segment_ids') or ():
        unit = (units or {}).get(segment_id) or _unit(client, namespace, segment_id)
        state = unit[1].get('projection_state')
        if state == 'completed':
            return  # Finished: linked then, or from before uploads were linked.
        users = _used(unit, deleted)
        if state != 'ready' and not users:
            used = set()  # Nobody can say where this unit's speech went, or will go.
            break
        used |= users
    link(uid, paths, used)


def still_needed_by(
    client: Any,
    namespace: str,
    uid: str,
    intake: dict[str, Any],
    purged: Collection[str],
    deleted: Collection[str],
    *,
    units: Mapping[str, tuple[dict[str, Any], dict[str, Any]]] | None = None,
) -> set[str]:
    """Who else needs the files of an upload that loses only the ``purged`` units, to be kept on its row.

    Its finish does not see those units any more. One of them can have filled a second conversation, and ``deleted``
    can name a source whose speech a merge has moved. A deleted one stays on the list: if nobody else needs the files,
    that finish finds it and owes their erasure.
    """
    if not intake.get('raw_capture_paths'):
        return set()
    used: set[str] = set()
    for segment_id in {*(intake.get('segment_ids') or ())} & {*purged}:
        used |= _used((units or {}).get(segment_id) or _unit(client, namespace, segment_id), deleted)
    return used
