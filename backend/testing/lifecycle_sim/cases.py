"""Journeys that run every time. Each one failed before the fix it names; one with ``open`` fails today."""

CASES: list[dict] = [
    {
        # Cards finish on the live words. The batch transcript then replaces the recording's words, and a finished card
        # appends every line that is not 92% the same (`present_in` in utils/conversations/v3/planner.py).
        'name': 'the batch transcript differs from the live words',
        'seed': 1,
        'engine': 'go',
        'kinds': ('live',),
        'trouble': 0.0,
        'extras': ('misheard',),
        'known': True,
        'open': 'said twice',
    },
    {
        # The person deletes a live recording. The phone was killed before it stamped the conversation on a file it
        # still holds, and later brings that file without a name. Nothing compares its time with the deletion.
        'name': 'a deleted recording is brought back by a file without its name',
        'seed': 324,
        'engine': 'python',
        'kinds': ('live',),
        'trouble': 0.0,
        'extras': ('late', 'delete', 'unnamed'),
        'known': False,
        'late_piece': 0,
        'open': 'deleted words came back',
    },
]
