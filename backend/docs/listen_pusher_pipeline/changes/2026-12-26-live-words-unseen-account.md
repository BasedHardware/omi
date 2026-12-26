# The open live page gets the server's words for an account the process has not seen

A phone session without server words opens a display-only stream while its live page is on screen
(`instant_live_text`, `routers/listen/watched_stream.py`). The stream object was attached once, at session start, and
only if the switch read on. On an event loop the switch reads off for an account this process has not learned yet
(`utils/reliability_flags.py`), so almost every session of a phone that did not ask for its own recogniser got none.

Now an "off" at session start is asked again after the lookup, in a task beside the start. The last page report is kept
until then, with the time it arrived. A start waits for the lookup already running instead of sending a second one. A
full lookup pool refuses and reads off, so the start asks again after 1 s and after 3 s more, then with the next report
of an open page. A lookup that brings no usable answer attaches nothing.

Once a stream object exists, every page report reaches it, whatever the switch reads at that moment. The process holds
answers for a limited number of accounts, and one pushed out reads off: a dropped "open" cost the words for up to a
minute, and a dropped "closed" could leave a paid stream open. The switch is still asked before anything opens.

## What must be known before the stream is paid for

- **The switches.** `instant_live_text` and `vendor_recognizer_on_opened_app` come from one read of the store. Until
  that read is in, nothing opens. A process keeps its last good rules when the store cannot be read, for every flag. For
  this decision they count for three minutes after the last successful read (`MAX_UNCONFIRMED_SECONDS`). Then an open
  stream closes and none opens until the store answers. A rule the writer would not have made (a text instead of a list
  of accounts, a share outside 0 to 100, an unknown platform) makes the pair unknown too. On a cold process a second
  account waits for the first load of the rules instead of taking the still empty list for an "off".
- **The recogniser.** `live_words_uses_omi_recognizer` reads the account's mark, its own-key state and the marks of its
  open recordings, at every opening and once a minute while a stream is open. Only an explicit "Omi's own" everywhere
  counts. Anything else, or a failed read, opens nothing and closes an open stream, and the session asks again after
  15 s. Each session start writes the mark if the stored one differs.
- **The plan.** No transcription allowance left means no live words, also outside plan enforcement, and an open stream
  stops. The page and its count share one read, and an answer of a read that started earlier never replaces a later one.
  These seconds are not billed: batch bills the same sound when it transcribes it. So they are counted against the
  plan's last balance until a later balance has gone down by as much. The count is per session. An account that plan
  enforcement does not decide for has only its yes or no, read each minute.
- **The phone's other stream.** `/v4/live-words` holds a place in Redis for each phone. This stream now takes the same
  place (`watched_slot.py`), so one phone never has two paid streams. The phone's own connection comes first: this
  stream waits while it is there, and is cut before that connection opens its provider. Of two listening sessions of a
  phone the later one gets the place. Without Redis nothing opens. These places count towards the limit of three phones
  per account. Sound held while the other connection had the words is dropped.

## One recording

Held sound, the provider stream and the lines on their way belong to one recording. They are dropped as soon as the
session moves to another one, or learns that this one is deleted, closed or gone, also when no new sound arrives. The
session learns that from its regular check of the stored recording, so a deletion takes until that check. A line that
is already being sent is not called back. The archive is not touched. The next recording opens its own stream.

Unchanged: the stream follows the open page, and its lines are sent to the phone and never stored.

`omi_listen_watched_stream_total` has three more outcomes, and all of them start at 0:

- `wanted`: a page of the session stayed open 5 s without a break, for the first time, and only this stream could give
  it words.
- `not_attached`: those of them without a stream at that moment.
- `first_line`: a stream whose first line was sent to the phone.

A session whose plan has not been read yet reads it once before it is counted. A provider that needs longer than those
5 s counts as `not_attached`, so a few are normal. Not counted: an account known not to use Omi's recogniser or without
the mark, and a phone whose own connection has the words. A mark that could not be read is counted.

`wanted` does not depend on the account's own lookup when the rule admits everyone, so this fault would have shown.

Most phone sessions now hold a stream object that never opens a stream. The background socket metric
(`omi_listen_pendant_background_connected_seconds_total`) therefore looks at whether a stream was ever opened.
