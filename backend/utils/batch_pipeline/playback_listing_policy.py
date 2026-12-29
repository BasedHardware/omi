"""Shared recording and card checks for playback metadata writes."""

from models.pre_pairing_quarantine import is_withheld
from utils.conversations.v3 import OWNER_DELETED, planner


class ListingRefused(Exception):
    """A closed reason for leaving a recording or card as it was."""


def check_listing(uid, cid, row):
    if not row or row.get('deleted') or row.get('discarded') or row.get(OWNER_DELETED):
        raise ListingRefused('deleted')
    if row.get('id', cid) != cid or row.get('owner_uid', uid) != uid or row.get('v3_claims_transferred_to'):
        raise ListingRefused('transferred')
    if row.get('sync_merged_into') or row.get('status') == 'merging' or row.get('merge_job_id'):
        raise ListingRefused('merged')
    # A recording or card its owner merely finished keeps its claims, so its sound is listed like any other.
    if row.get('deleted_spans') or row.get(planner.CUT_FIELD):
        raise ListingRefused('cut')
    if (
        is_withheld(row)
        or row.get('v3_audio_erased')
        or row.get('v3_audio_purge_pending')
        or row.get('record_audio_removal_pending')
    ):
        raise ListingRefused('withheld')
    if row.get('private_cloud_sync_enabled') is False or (row.get('data_protection_level') or 'enhanced') not in (
        'enhanced',
        'standard',
    ):
        raise ListingRefused('storage_off')
