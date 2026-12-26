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
from typing import Any, NamedTuple

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import (
    audio_purge,
    batch_pipeline_purge,
    conversation_merge_jobs,
    conversation_tombstones,
    session_audio_purge_jobs,
)
from database.batch_pipeline_staging import INTAKE_ORIGINALS_LINKED
from utils.other import storage

logger = logging.getLogger(__name__)

PLACED = frozenset({'persisted', 'ready', 'completed'})  # Projection states after the last part of a unit.


def follow(uid: str, paths: Collection[str], conversation_ids: Collection[str]) -> None:
    """Catch up with a conversation that a person deleted or merged before its link was there to be found."""
    for cid in sorted(conversation_ids):
        if conversation_tombstones.deleted_by_owner(uid, cid):
            session_audio_purge_jobs.owe_originals(uid, cid)
        elif target := conversation_merge_jobs.merge_target(uid, cid):
            link(uid, paths, {target})


def link(uid: str, paths: Collection[str], conversation_ids: set[str] | None) -> None:
    """Add these conversations, or those they were merged into, to the links of these files. Safe to repeat.

    None: nobody can say which conversations need these files. They lose their links, so nothing erases them.
    """

    @functools.cache
    def holder(cid: str) -> str:
        # A merge leaves its source no row and no marker, so nobody could ever delete what is linked to it.
        target = conversation_merge_jobs.merge_target(uid, cid)
        return holder(target) if target else cid

    bucket = storage.get_private_cloud_sync_bucket()
    gate = functools.partial(storage.owner_storage_write_gate, uid, bucket)
    try:
        links = audio_purge.link_originals(bucket, uid, paths, conversation_ids, holder=holder, write_gate=gate)
    except (GoogleAPICallError, RetryError) as error:
        # What it says names the file, so only its type goes on.
        raise RuntimeError(f'original uploads not linked: {type(error).__name__}') from None
    follow(uid, paths, links)


def link_finished(store: Any, binding: Any, result: dict[str, Any]) -> None:
    """Link the files of an upload whose every unit is placed. Call before its rows retire, so a failure repeats."""
    if binding.native_record:
        return  # A live recording. Its row lists no such files.
    intake = store.ref('intakes', binding.job_id).get().to_dict() or {}
    paths = intake.get('raw_capture_paths')
    if not paths:
        return
    results = [store.ref('results', unit).get().to_dict() or {} for unit in intake.get('segment_ids') or ()]
    noted = batch_pipeline_purge.noted_users(intake, binding.segment_ids)
    if noted is None or any(row.get('projection_state') == 'erased' for row in results):
        # A purged unit did not say on this row where its speech had gone.
        return link(binding.owner_id, paths, None)
    used = {*(result.get('new_memories') or ()), *(result.get('updated_memories') or ())}
    used = used or set().union(*map(batch_pipeline_purge.placed_in, results))
    link(binding.owner_id, paths, used | noted)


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


def owe_waiting(uid: str, paths: Collection[str]) -> None:
    """The owner cancelled an upload that lists these files. Owe what waited for its end.

    Another upload can have linked them to a conversation that is deleted by now. The caller holds the account gate,
    so no label changes here.
    """
    bucket = storage.get_private_cloud_sync_bucket()
    for cid in audio_purge.link_originals(bucket, uid, paths, set(), holder=str, write_gate=None):
        if conversation_tombstones.deleted_by_owner(uid, cid):
            session_audio_purge_jobs.owe_originals(uid, cid)


class UnitUse(NamedTuple):
    state: str | None
    users: set[str]
    upload_units: frozenset[str]


def unit_use(job: dict[str, Any], result: dict[str, Any], deleted: Collection[str]) -> UnitUse:
    """How far one unit got, and its conversations. A purge takes a unit even before its speech is placed.

    Speech is placed part by part, and until the last one the next can go to a conversation nobody knows yet. Only a
    unit without any placed part is certain to stop here, because it names a deleted conversation itself; one that
    names it as an earlier choice (``source_alias_fallback``) goes on. Both of those that go on count as erased.
    """
    parts = result.get('projection_parts') or {}
    state = result.get('projection_state')
    waits = state not in PLACED or any(part.get('state') == 'quarantined' for part in parts.values())
    if waits and (parts or job.get('source_alias_fallback')):
        state = 'erased'
    placed = {**job, 'projection': result.get('projection')}
    named = {cid for cid in deleted if batch_pipeline_purge.row_belongs(placed, cid)}
    return UnitUse(state, named | batch_pipeline_purge.placed_in(result), batch_pipeline_purge.units_of_upload(job))


def _unit_use(client: Any, namespace: str, segment_id: str, deleted: Collection[str]) -> UnitUse:
    job, result = (
        client.collection(f'{namespace}_{table}').document(segment_id).get().to_dict() or {}
        for table in ('jobs', 'results')
    )
    return unit_use(job, result, deleted)


def link_before_purge(
    client: Any,
    namespace: str,
    uid: str,
    intake: dict[str, Any],
    deleted: Collection[str],
    *,
    units: Mapping[str, UnitUse] | None = None,
) -> None:
    """Link the files of an upload, before a purge removes the only row that lists them.

    ``deleted``: the conversations it purges, none if they all stay.
    ``units``: the ``unit_use`` of units whose rows this purge has removed already.
    """
    paths = intake.get('raw_capture_paths')
    if not paths or intake.get(INTAKE_ORIGINALS_LINKED):
        return
    uses = [
        (units or {}).get(segment_id) or _unit_use(client, namespace, segment_id, deleted)
        for segment_id in intake.get('segment_ids') or ()
    ]
    noted = batch_pipeline_purge.noted_users(intake, frozenset().union(*(use.upload_units for use in uses)))
    finished = intake.get('expires_at') or any(use.state == 'completed' for use in uses)
    if noted is None or any(
        use.state == 'erased' or (use.state != 'ready' and not use.users and not finished) for use in uses
    ):
        # Nobody can say where that unit's speech went, or will go. An erased one is what a purge that stopped left.
        return link(uid, paths, None)
    link(uid, paths, noted.union(*(use.users for use in uses)))


def still_needed_by(
    client: Any,
    namespace: str,
    uid: str,
    intake: dict[str, Any],
    purged: Collection[str],
    deleted: Collection[str],
    *,
    units: Mapping[str, UnitUse] | None = None,
) -> set[str] | None:
    """Who else needs the files of an upload that loses only the ``purged`` units, to be kept on its row.

    Its finish does not see those units any more. One of them can have filled a second conversation, and ``deleted``
    can name a source whose speech a merge has moved. A deleted one stays on the list: if nobody else needs the files,
    that finish finds it and owes their erasure.
    None: one of these units cannot say. More of its speech can go somewhere, or another purge erased it and stopped.
    """
    if not intake.get('raw_capture_paths') or intake.get(INTAKE_ORIGINALS_LINKED):
        return set()
    used: set[str] = set()
    for segment_id in {*(intake.get('segment_ids') or ())} & {*purged}:
        use = (units or {}).get(segment_id) or _unit_use(client, namespace, segment_id, deleted)
        if use.state == 'erased':
            return None
        used |= use.users
    return used
