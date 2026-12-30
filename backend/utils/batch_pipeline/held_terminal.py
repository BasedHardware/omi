"""Pure retained-hold classification shared by merge and partial projection."""

from config.policy import RecoveryPolicy

# A reviewed operator intent that is not settled can still change its unit.
OPERATOR_INTENTS = ('speech_redrive', 'terminal_disposition', 'silence_disposition')

# Refusal reasons shared by the hold writer and the automatic-redrive guards.
RETAINED_DIGEST_CHANGED = 'retained_digest_changed'
AUDIO_DELETED = 'audio_deleted'


def refused_for_good(job: dict) -> bool:
    """The owner deleted this audio, or its pinned source repeatedly disagrees with its digest.

    Such a source cannot be re-read into the original manifest. Automatic
    maintenance must not requeue either; a reviewed operator redrive still can.
    """
    if job.get('recovery_state') != 'failed_held':
        return False
    recovery = job.get('recovery')
    if not isinstance(recovery, dict):
        return False
    refusal = recovery.get('refusal')
    return isinstance(refusal, dict) and refusal.get('reason') in (RETAINED_DIGEST_CHANGED, AUDIO_DELETED)


def held_without_recovery(job: dict) -> bool:
    """A quarantined unit that nothing automatic will change.

    Its recovery settled without words or hit the hard independent duration
    limit before spending (``failed_held``), or its
    recorded recovery policy is off and no paid call was ever authorized. Either
    way its encrypted audio stays server-side for a reviewed operator redrive.
    """
    retained_dead = job.get('state') == 'dead' and job.get('dead_letter_reason') in {'held_expired', 'input_expiring'}
    parked = job.get('state') == 'quarantine_parked'
    if (job.get('state') != 'quarantined' and not retained_dead and not parked) or job.get('result'):
        return False
    if any(
        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
        for key in OPERATOR_INTENTS
    ):
        return False
    if parked or retained_dead or job.get('recovery_state') == 'failed_held':
        return True
    raw = (job.get('policy_parts') or {}).get('recovery')
    return (
        job.get('recovery_state') == 'held'
        and not job.get('recovery')
        and isinstance(raw, dict)
        and not RecoveryPolicy.from_dict(raw).recovery_enabled
    )


# Out of the owner's queue or stopped in it, without a result. Most come back by themselves: recovery runs, an expired
# hold is queued again every night, a sweep lifts parked ones. An operator can send any of them again.
HELD_STATES = ('quarantined', 'quarantine_parked', 'dead')
HELD_FIELDS = ('recovery_state', 'recovery')  # What ``refused_for_good`` reads.
MAX_HELD = 5000


def may_come_back(rows: list[tuple[str, dict]]) -> list[str]:
    """Those of an owner's held pieces that can still be recognised. Which path would bring them back is not guessed."""
    if len(rows) >= MAX_HELD:
        raise ValueError('more held pieces than one read covers')
    return [key for key, row in rows if not refused_for_good(row)]


def assignment_held_without_recovery(job: dict, entry: dict) -> bool:
    """An assignment-quarantined unit that nothing automatic will change.

    The quarantined receipt is replay-fenced and the job is recovery-held: no
    sweep reassigns the row and no worker redrive is pending. Only a reviewed
    operator redrive (for example after a discarded record is restored) can
    move it; until then its committed result and encrypted audio stay put.
    """
    if (entry.get('projection') or {}).get('state') != 'quarantined':
        return False
    if job.get('recovery_state') != 'held':
        return False
    return not any(
        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
        for key in OPERATOR_INTENTS
    )
