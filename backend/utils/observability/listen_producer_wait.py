"""Outcomes of a returning phone's wait for its recording (SCA-9435). Closed labels; never identifiers."""

from prometheus_client import Counter, Histogram

# claimed: the old connection let go. new_recording: the recording had ended. in_use: the old one still gets sound.
# overlap: another connection stored sound meanwhile, which the packets held back could repeat.
# no_answer: the server still counts the old connection as open, and its process never answered. still_storing: it
# answered, but had not finished storing its sound in time.
OUTCOMES = (
    'claimed',
    'new_recording',
    'in_use',
    'overlap',
    'no_answer',
    'still_storing',
    'phone_left',
    'draining',
    'full',
    'error',
)
ANSWERS = ('in_use', 'closing', 'taken_back')

WAIT_TOTAL = Counter(
    'omi_listen_producer_wait_total', 'Connections that found their recording busy, by how the wait ended', ['outcome']
)
WAIT_SECONDS = Histogram(
    'omi_listen_producer_wait_seconds',
    'Seconds a connection waited for its busy recording',
    buckets=(0.5, 1, 2, 3.5, 5.5, 8, 10, 12.5, 15, 20),
)
ANSWER_TOTAL = Counter('omi_listen_producer_answer_total', 'Answers of a recording holder asked to let go', ['answer'])
for _outcome in OUTCOMES:
    WAIT_TOTAL.labels(outcome=_outcome)
for _answer in ANSWERS:
    ANSWER_TOTAL.labels(answer=_answer)


def record_wait(outcome: str, seconds: float) -> None:
    WAIT_TOTAL.labels(outcome=outcome if outcome in OUTCOMES else 'error').inc()
    WAIT_SECONDS.observe(max(0.0, seconds))


def record_answer(answer: str) -> None:
    ANSWER_TOTAL.labels(answer=answer).inc()
