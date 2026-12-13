# Speaker embedding order under budget pressure

Playback speaker resolution starts in chronological order. When the observed
embedding pace can no longer cover the pending segments, it ranks them by
active audio inside each centered, verified candidate clip, capped by valid
word-duration evidence where available. Pauses and speech outside the clip
cannot increase its score. Ranking uses the cached decoded audio and makes
no additional storage reads or embedding requests.

The original-batch path prioritizes speaker labels with the most proven word
time when the attempt cap would omit some eligible labels.
