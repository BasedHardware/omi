from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from database import cloud_admission_grace as store
from database.device_pairing_state import get_or_update_device_pairing_state
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.cloud_admission import AdmitCloud, Facts, FundingReason, Grace, RefuseKeepOnDevice, RefuseReason, admit_cloud

START = 1798761599  # One second before the UTC year boundary.
WINDOW = 7 * 86400
GRACE = Grace('in_first', START, START + 172800, None)


@pytest.mark.parametrize(
    'facts,reason',
    [
        (Facts(START, paid=True), FundingReason.PAID),
        (Facts(START, paid=True, trialing=True), FundingReason.TRIAL),
        (Facts(START, byok=True), FundingReason.BYOK),
        (Facts(START, support_seconds=1), FundingReason.SUPPORT_CREDIT),
        (Facts(START, grace=GRACE), FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE),
        (Facts(GRACE.expires_at - 1, grace=GRACE), FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE),
        (Facts(START - 1, grace=GRACE), RefuseReason.UNENTITLED),
        (Facts(GRACE.expires_at, grace=GRACE), RefuseReason.UNENTITLED),
        (Facts(START, grace=replace(GRACE, consumed_at=START)), RefuseReason.UNENTITLED),
        (Facts(START), RefuseReason.UNENTITLED),
        (Facts(START + 1), RefuseReason.UNENTITLED),
        (Facts(START, first_paired_at=START), FundingReason.FIRST_PAIRING_WINDOW),
        (Facts(START + WINDOW - 1, first_paired_at=START), FundingReason.FIRST_PAIRING_WINDOW),
        (Facts(START + WINDOW, first_paired_at=START), RefuseReason.UNENTITLED),
        (Facts(START - 1, first_paired_at=START), RefuseReason.UNENTITLED),
        # The window answers before support credit, which takes over once it closes.
        (Facts(START, first_paired_at=START, support_seconds=1), FundingReason.FIRST_PAIRING_WINDOW),
        (Facts(START + WINDOW, first_paired_at=START, support_seconds=1), FundingReason.SUPPORT_CREDIT),
        (Facts(START, first_paired_at=START, grace=GRACE), FundingReason.FIRST_PAIRING_WINDOW),
        (Facts(START, first_paired_at=START, paid=True), FundingReason.PAID),
        (Facts(START, first_paired_at=START, active=False), RefuseReason.INACTIVE),
        (Facts(START, active=False), RefuseReason.INACTIVE),
        (Facts(START, unavailable=True, paid=True), RefuseReason.UNAVAILABLE),
        (Facts(START, invalid_usage=True), RefuseReason.INVALID_USAGE),
    ],
)
def test_admission(facts, reason):
    expected = AdmitCloud(reason) if isinstance(reason, FundingReason) else RefuseKeepOnDevice(reason)
    assert admit_cloud(facts) == expected


def test_decline_cannot_rearm_extend_or_recreate_a_user():
    client = StrictFirestore({('users', 'owner'): {'keep': 1}}, require_begun=True)
    for invoice, started in [('in_first', START), ('in_first', START + 1), ('in_second', GRACE.expires_at + 1)]:
        store.stamp('owner', invoice, started, firestore_client=client)
    store.stamp('erased', 'in_other', START, firestore_client=client)
    [owed] = [client.rows.pop(key) for key in list(client.rows) if key[0] == 'go_paid_releases']
    assert owed['uid'] == 'owner'  # only the grant that was stored asks for held audio
    assert client.rows == {('users', 'owner'): {'keep': 1, store.FIELD: vars(GRACE)}}


@pytest.mark.parametrize('raw', [None, '', 'not a date', True, 0, {}])
def test_missing_or_malformed_pairing_is_no_window(raw):
    client = StrictFirestore({('users', 'owner'): {store.FIRST_PAIRED: raw}})
    paired = store.read_funding('owner', include_credit=False, firestore_client=client)[2]
    assert paired is None
    assert admit_cloud(Facts(START, first_paired_at=paired)) == RefuseKeepOnDevice(RefuseReason.UNENTITLED)


def test_pairing_again_or_pairing_another_pendant_never_moves_the_window():
    """Through the real pairing writer: the field the window reads is fixed by the first pairing."""
    client = StrictFirestore({('users', 'owner'): {'created_at': START}})
    first = datetime.fromtimestamp(START, timezone.utc)
    for device, days in [('AA:01', 0), ('AA:01', 6), ('BB:02', 8), ('AA:01', 30)]:
        get_or_update_device_pairing_state(
            'owner', device, mark_paired=True, now=first + timedelta(days=days), firestore_client=client
        )
        assert store.read_funding('owner', include_credit=False, firestore_client=client)[2] == START
