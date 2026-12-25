"""Journeys that run every time. Each one failed before the fix it names; one with ``open`` still shows a known bug."""

CASES: list[dict] = [
    {
        # 632ab88db7: Python Batch gave an uploaded recording text and no audio files.
        'name': 'an uploaded recording plays (Python)',
        'seed': 202,
        'engine': 'python',
        'kinds': ('upload',),
        'trouble': 0.0,
        'extras': (),
        'known': False,
    },
    {
        # ee19b32f81: Go Batch gave an uploaded recording text and let its only audio expire.
        'name': 'an uploaded recording plays (Go)',
        'seed': 201,
        'engine': 'go',
        'kinds': ('upload',),
        'trouble': 0.0,
        'extras': (),
        'known': True,
    },
    {
        # a68d27c503: a lost claim on the GPU ended the recording as failed.
        'name': 'Go loses its claim on the GPU',
        'seed': 635,
        'engine': 'go',
        'kinds': ('upload', 'upload'),
        'trouble': 0.95,
        'only': ('gpu',),
        'extras': (),
        'known': True,
    },
    {
        # 533f0793c2: when the first write of a conversation never landed, nobody made it again.
        'name': 'the first write of a conversation never lands',
        'seed': 610,
        'engine': 'go',
        'kinds': ('upload',),
        'trouble': 0.95,
        'only': ('publish',),
        'extras': (),
        'known': True,
    },
    {
        # cba4f36177: a phone upload replaced a live line that runs past its end, and the rest of the line was lost.
        # Today the line stays whole, so its start is said twice, and the overlap pushes the end out of the playable
        # audio.
        'name': 'a live line runs past the end of a phone upload',
        'seed': 577,
        'engine': 'go',
        'kinds': ('live',),
        'trouble': 0.0,
        'extras': ('late', 'overlap'),
        'known': True,
        'open': ('said twice', 'no playable audio'),
    },
    {
        # The final pass over the live audio replaced the words the phone had brought for a hole in it
        # (`replace_record` in utils/batch_pipeline/live_projection.py). What is left is the case above.
        'name': 'the final pass comes after the phone filled a hole',
        'seed': 581,
        'engine': 'go',
        'kinds': ('live',),
        'trouble': 0.0,
        'extras': ('late', 'overlap'),
        'known': True,
        'open': ('said twice', 'no playable audio'),
    },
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
    {
        # Go transcribes the live audio as one session and a file the phone held as another. Both belong to one
        # conversation, and `UNIQUE (uid, conversation_id)` in 001_session.sql lets only one of them in. The file stays
        # "processing" forever.
        'name': 'a held file of a recording Go already transcribed',
        'seed': 112,
        'engine': 'go',
        'kinds': ('live', 'upload'),
        'trouble': 0.0,
        'extras': ('big', 'late'),
        'known': True,
        'open': 'no text',
    },
    {
        # The phone sends seconds the live audio already has. `download_audio_chunks_and_merge` in
        # utils/other/storage.py plays both copies one after the other, so later words sound too late and the last
        # ones are cut off.
        'name': 'the phone sends a whole live recording again',
        'seed': 106,
        'engine': 'go',
        'kinds': ('live',),
        'trouble': 0.0,
        'extras': ('copy',),
        'known': True,
        'open': 'no playable audio',
    },
]
