# LIFECYCLE: permanent
"""Release-only recovery of named regional reservations. Dry run unless --apply. Counts only."""

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
import os
import stat
import sys


def private_output():
    # Native clients and import errors can include object names. Only our
    # aggregate result gets a handle to the job's log stream.
    logging.disable(logging.CRITICAL)
    output = os.fdopen(os.dup(1), 'w')
    sys.excepthook = lambda *_: print('{"failed_closed":1}', file=output, flush=True)
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    return output


if __name__ == '__main__':
    output = private_output()

import google.auth
from google.auth import compute_engine
from google.auth.transport.requests import Request
from google.cloud import firestore, storage

from config.record_wal_storage import private_archive_bucket, raw_live_regional_bucket
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.conversation_sources import names_a_document
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.listen_audio_writers import WRITERS
from database.raw_live_routes import route_ref
from scripts import regional_route_media as media
from scripts.regional_route_media import Refusal, require

BLOCKED = (
    'deleted',
    'is_deleted',
    'discarded',
    'record_audio_removal_pending',
    'v3_audio_purge_pending',
    'v3_audio_erased',
    'v3_owner_deleted',
    'deleted_spans',
    'send_blocked_spans',
    'merge_job_id',
    'sync_merged_into',
    'transcript_corrections_moved_to',
    'merge_rollback',
)


def validate(batch, client, bucket):
    require(batch['database'] == client._database_string == 'projects/based-hardware/databases/omi-uc1')
    require(bucket.name and bucket.name == raw_live_regional_bucket() == batch['bucket'])
    entries = batch['entries']
    require(isinstance(entries, list) and 0 < len(entries) <= 5000)
    seen = set()
    for item in entries:
        require(item['action'] in ('publish', 'rebuild', 'clear'))
        require(all(names_a_document(item[k]) for k in ('uid', 'conversation_id')))
        media.identity(item)
        key = item['path'].removesuffix('.enc')
        require(key not in seen)
        seen.add(key)
        if item['action'] != 'clear':
            require(item['media_generation'].isdecimal())
        if item['action'] == 'publish':
            require(item['manifest_generation'].isdecimal())
    return entries


def exited(proof, snapshot):
    # Routes have no producer id. Release must match the exact reservation to
    # independent process-exit and in-flight request drain evidence.
    if isinstance(proof, dict) and proof.get('state') == 'running':
        raise Refusal('still_running')
    try:
        version = snapshot.update_time
        exit_at = datetime.fromisoformat(proof['exited_at'])
        drained = datetime.fromisoformat(proof['drained_at'])
        valid = (
            proof['state'] == 'exited'
            and proof['route_version'] == version.rfc3339()
            and all(
                isinstance(proof[k], str) and proof[k].strip()
                for k in ('process', 'binding_ref', 'exit_ref', 'drain_ref')
            )
            and version <= exit_at < drained <= datetime.now(timezone.utc)
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        valid = False
    require(valid, 'unproven_exit')


def checked(client, tx, item, ref, bucket):
    uid, cid = item['uid'], item['conversation_id']
    snap = ref.get(transaction=tx)
    row = snap.to_dict() or {}
    require(
        row.get('bucket') == bucket.name and row.get('conversation_id') == cid and row.get('path') == item['path'],
        'route_changed',
    )
    if 'receipt' in row or 'published_for' in row:
        prior = row.get('receipt') or {}
        require(
            row.get('published_for') == cid
            and prior.get('conversation_id') == cid
            and prior.get('path') == item['path']
            and prior.get('bucket') == bucket.name
            and 'pending_for' not in row,
            'route_changed',
        )
        raise Refusal('already_published')
    require(
        set(row) <= {'bucket', 'conversation_id', 'path', 'pending_for'} and row.get('pending_for', cid) == cid,
        'route_changed',
    )
    if item['action'] == 'clear':
        if 'pending_for' not in row:
            raise Refusal('already_clear')
        exited(item.get('proof', {}), snap)
    snapshots = {}
    # Reads account deletion, opt-out, privacy purge, conversation and its
    # tombstone inside this same transaction. Never mint authority on a dry run.
    assert_batch_write_allowed(
        client, tx, uid, conversation_ids=(cid,), snapshots=snapshots, live=True, allow_token_mint=False
    )
    current = snapshots['conversations'][cid]
    require(current and current.get('id', cid) == cid and current.get('owner_uid', uid) == uid, 'missing_row')
    require(
        not account_recording_policy_denies(snapshots['user']) and current.get('private_cloud_sync_enabled') is True,
        'privacy',
    )
    require(current.get('status') != 'merging' and not any(current.get(k) for k in BLOCKED), 'claimed')
    require(current.get(WRITERS, {}) == {}, 'writer_present')
    if item['action'] in ('publish', 'rebuild'):
        require(
            item['path'].endswith('.enc') == (snapshots['user'].get('data_protection_level', 'enhanced') == 'enhanced'),
            'protection_changed',
        )
    return row


def record(journal, **entry):
    journal.write(json.dumps(entry, allow_nan=False, sort_keys=True) + '\n')
    journal.flush()
    os.fsync(journal.fileno())


def repair(client, private, bucket, item, journal):
    uid, cid, path, action = (item[k] for k in ('uid', 'conversation_id', 'path', 'action'))
    ref = route_ref(client, uid, path)

    def guarded(body):
        @firestore.transactional
        def commit(tx):
            with external_write_fence(uid, firestore_client=client, transaction=tx):
                before = checked(client, tx, item, ref, bucket)
                return body(tx, before)

        # Never automatically retry a transaction with an external side effect.
        return commit(client.transaction(max_attempts=1))

    def absent():
        require(media.empty((private, bucket), path, media.manifest_name(path)), 'objects_present')

    def publish(tx, before):
        require(before == original, 'route_changed')
        patch = {'pending_for': firestore.DELETE_FIELD}
        if action == 'clear':
            absent()
        else:
            result = media.receipt(bucket, item, plan, generation)
            patch.update(receipt=result, published_for=cid)
        record(journal, operation='route', before=before, after={k: v for k, v in patch.items() if k != 'pending_for'})
        tx.update(ref, patch)

    def create(tx, before):
        require(before == original, 'route_changed')
        require(media.empty((private, bucket), media.manifest_name(path)), 'objects_present')
        blob = bucket.get_blob(path, **media.IO)
        require(blob and str(blob.generation) == item['media_generation'], 'generation_changed')
        _, payload, fields = plan
        record(journal, operation='manifest', before=before, manifest_before=None, fields=fields)
        new_generation = media.create_manifest(bucket, item, payload, fields)
        record(journal, operation='created', path=fields['manifest_path'], generation=new_generation)
        return new_generation

    original = guarded(lambda tx, before: before)
    generation = item.get('manifest_generation')
    if action == 'clear':
        absent()
    else:
        plan = media.prepare(bucket, item)
        if action == 'rebuild':
            require(media.empty((private, bucket), media.manifest_name(path)), 'objects_present')
    if journal is None:
        return 'would_' + action
    if action == 'rebuild':
        generation = guarded(create)
    guarded(publish)
    return {'publish': 'published', 'rebuild': 'rebuilt', 'clear': 'cleared'}[action]


def run(client, private, bucket, batch, *, journal=None):
    counts = Counter()
    for item in validate(batch, client, bucket):
        try:
            outcome = repair(client, private, bucket, item, journal)
        except Refusal as error:
            outcome = error.args[0]
        except (BatchPrivacyBlocked, DestructiveOperationInProgress):
            outcome = 'privacy'
        except (KeyError, TypeError, ValueError, IndexError, OverflowError):
            outcome = 'invalid_pack'
        except OSError:
            raise  # A journal failure stops the entire run.
        except Exception:
            outcome = 'uncertain'
        counts[outcome] += 1
    return dict(counts)


def runtime_clients():
    # Use the same attached service identity for both clients, including dry runs.
    require(not os.getenv('FIRESTORE_EMULATOR_HOST') and not os.getenv('STORAGE_EMULATOR_HOST'))
    credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
    require(isinstance(credentials, compute_engine.Credentials))
    credentials.refresh(Request())
    require(credentials.service_account_email == 'backend-runtime@based-hardware.iam.gserviceaccount.com')
    client = firestore.Client(project='based-hardware', database='omi-uc1', credentials=credentials)
    objects = storage.Client(project='based-hardware', credentials=credentials)
    return client, objects.bucket(private_archive_bucket()), objects.bucket(raw_live_regional_bucket())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--journal')
    args = parser.parse_args()
    require(args.apply == bool(args.journal))
    with os.fdopen(os.open(args.input, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 and info.st_size <= 16 * 1024**2)
        batch = json.load(stream)
    client, private, bucket = runtime_clients()
    target = nullcontext()
    if args.apply:
        require(not os.stat(os.path.dirname(args.journal) or '.').st_mode & 0o077)
        target = os.fdopen(os.open(args.journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w')
    with target as journal:
        return run(client, private, bucket, batch, journal=journal)


if __name__ == '__main__':
    try:
        totals = main()
    except BaseException:
        totals = {'failed_closed': 1}
    print(json.dumps(totals, sort_keys=True), file=output, flush=True)
    sys.exit(int(bool(totals.get('uncertain') or totals.get('failed_closed'))))
