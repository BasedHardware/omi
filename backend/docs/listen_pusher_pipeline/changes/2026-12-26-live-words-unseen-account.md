# The open live page gets the server's words for an account the process has not seen

A phone session without server words opens a display-only stream while its live page is on screen
(`instant_live_text`, `routers/listen/watched_stream.py`). The stream object was attached once, at session start, and
only if the switch read on. On an event loop the switch reads off for an account this process has not learned yet
(`utils/reliability_flags.py`), so almost every session of a phone that did not ask for its own recogniser got none.

Now an "off" at session start is asked again after the lookup, in a task beside the start. The last page report is kept
until then, with the time it arrived. A start waits for the lookup already running instead of sending a second one. A
full lookup pool refuses and reads off, so the start asks again after 1 s and after 3 s more, then with the next report
of an open page. A failed lookup attaches nothing.

Once a stream object exists, every page report reaches it, whatever the switch reads at that moment. The process holds
answers for a limited number of accounts, and one pushed out reads off: a dropped "open" cost the words for up to a
minute, and a dropped "closed" could leave a paid stream open. The switch is still asked before anything opens.

An account under `vendor_recognizer_on_opened_app` still gets no second stream: both switches now come from one read of
the store, and while that read is not in, nothing opens. On a cold process a second account waits for the first load of
the rules instead of taking the still empty list for an "off".

An account with no transcription allowance left gets no live words, also outside plan enforcement, and an open stream
stops passing sound and lines on once the allowance is used up. Its recording goes on. A denied page reads the plan
once; after that the usage loop's reading each minute decides.

Unchanged: the stream follows the open page, and its lines are sent to the phone and never stored.

`omi_listen_watched_stream_total` has three more outcomes, and all of them start at 0:

- `wanted`: a page of the session stayed open 5 s without a break, for the first time, and only this stream could give
  it words.
- `not_attached`: those of them without a stream at that moment.
- `first_line`: a stream whose first line was sent to the phone.

A session whose plan has not been read yet reads it once before it is counted. A provider that needs longer than those
5 s counts as `not_attached`, so a few are normal.

`wanted` does not depend on the account's own lookup when the rule admits everyone, so this fault would have shown.

Most phone sessions now hold a stream object that never opens a stream. The background socket metric
(`omi_listen_pendant_background_connected_seconds_total`) therefore looks at whether a stream was ever opened.
