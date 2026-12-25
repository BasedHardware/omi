# A voice note with almost no speech no longer shows an invented subtitle credit

A clatter, a tap or a cat can put one to three windows (0.1 s) of "speech" in a voice note. The note then went to a
recognizer, and the any-language model answers near-silence with subtitle credits and video sign-offs. The composer
filled with them.

`utils/chat.py` now treats the answer as silence when the whole text is such a line (the patterns of
`utils/stt/credit_lines.py`) and the strict speech check found less than 0.1 s: nobody can say one in that
time. Every app shows its existing "didn't catch that" state, nothing is sent to chat and no allowance is used. It
applies to uploaded notes, desktop push-to-talk and messaging voice notes. Live push-to-talk sends audio as it
arrives and is unchanged.

There is deliberately no minimum length. A real "stop" in a loud kitchen is one window long too, a 1.0 s floor loses
nearly every one-word answer, and neither loudness nor a second recognizer separated the two without losing real
words. Other invented words in such a clip therefore still come through. `python -m testing.short_voice` prints the
measured set.
