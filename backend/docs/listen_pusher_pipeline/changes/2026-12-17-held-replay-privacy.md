# Held audio after a recording privacy change

SCA-9491 extends the existing held-audio 404 to recordings blocked by a privacy change so clients stop retrying. The job stays held and the audio stays stored. No flag or migration is needed. The [download test](../../../tests/unit/test_held_local_replay.py) checks both privacy changes and deleted conversations.
