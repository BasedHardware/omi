# Finish short uploads after two successful empty replies

When both vendors answer normally with no words on an external upload with less than
two seconds of measured speech, Go completes the piece without text or owner minutes.
This avoids asking the phone to resend audio both providers have already processed.
The first reply still asks the other vendor. Each must report a positive audio
duration at most half a second shorter than the clip. A resumed Soniox job uses its
completed status. A missing, invalid or shorter duration, errors, ambiguous first
replies, GPU handovers and uploads with two seconds or more keep their existing behavior.

The two-second test is independent of the sending minimum. The current default
skips these pieces before recognition. Install workers before reducing the minimum.
An older worker on either attempt leaves the previous failure behavior.
The counter `omi_go_batch_quiet_uploads_total` records new settlements by provider order.
A successful empty piece is `no_words` for late rollover, which treats the audio as
processed. This change does not enable rollover or change the sending minimum.

`omi_go_batch_empty_reply_duration_total` counts every successful empty provider
reply at any speech length, before the settlement decision. Labels are provider
(modulate or soniox) and result (ok, missing_or_zero including invalid values,
or too_short). A piece can have two replies. These counts cannot identify pairs.
