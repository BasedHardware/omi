"""A held unit whose first recognizer answered and whose second could not be asked yet.

The check before each request (``dispatch_hold``) can be out of reach for minutes. The unit then goes back to the
ordinary wait with the first answer on its marker (``first_answer``) and later asks only the second recognizer."""

# LIFECYCLE: permanent

from prometheus_client import Counter

from utils.batch_pipeline.recovery_disposition import MultilingualEmpty, RecoveryProviderFailed, WordsWithoutVad

SECOND_WAITS = Counter(
    'omi_batch_recovery_second_wait_total',
    'Held units that wait to ask the second recognizer: waiting (went back), returned (asks again), '
    'finished (has a result), failed (ended without one)',
    ['outcome'],
)
for _outcome in ('waiting', 'returned', 'finished', 'failed'):
    SECOND_WAITS.labels(_outcome)


def saved_failure(answer, duration, spans):
    """The first recognizer's saved answer, as the error its call raised."""
    if answer['outcome'] == 'empty':
        return MultilingualEmpty(duration, spans)
    if answer['outcome'] == 'words':
        return WordsWithoutVad(answer['word_count'])
    return RecoveryProviderFailed(duration, spans)
