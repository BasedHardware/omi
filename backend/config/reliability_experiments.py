"""Reliability experiments: candidate behaviour changes that stay off unless switched on.

Production's behaviour is the baseline. A proposed change to it lives in the same function it
changes, behind ``enabled('<name>', uid)``, and does nothing for an account until that account is
admitted. Each name is one rule in the Omi flag store (``kind: posthog`` rows in
``config/feature-flags.yaml``); the mobile app reads the same rule through ``GET /v1/flags``
(app/lib/services/experiments/reliability_flags.dart), so one rule switches both sides for an account:

    python scripts/omi_flags.py --project <project> set fast_end_feedback --active --allow <uid> --reason "..."

No rule, an inactive rule, an unreadable store or no account id all read as off.

``OMI_RELIABILITY_EXPERIMENTS`` is a development override for a local stack, where there is no flag
store: a comma list of names (or ``all``) that are on for every account. No deployed environment sets
it. It is read per call, so tests toggle it with monkeypatch.setenv.

The store is read through a resolver bound at process start (``utils.rollout_cohorts``), because this
module sits below ``utils``. On an event loop the resolver never reads the store inline: it answers
from what it last learned for that account and refreshes on a worker thread, so the first check for an
account in a process may read off for a moment. An async caller that must not miss that first check
calls ``await warm(uid)`` first.
"""

from __future__ import annotations

import os
from typing import Any, Awaitable, Callable

ENV = 'OMI_RELIABILITY_EXPERIMENTS'

# Flag store keys. The names double as the experiment names used at call sites.
RECEIPT_LONG_POLL_FLAG_KEY = 'receipt_long_poll'
BATCH_FRAME_OUTCOMES_FLAG_KEY = 'batch_frame_outcomes'
END_OPEN_CONVERSATION_FLAG_KEY = 'end_open_conversation'
FAST_END_FEEDBACK_FLAG_KEY = 'fast_end_feedback'
END_BUTTON_BY_DEVICE_FLAG_KEY = 'end_button_by_device'
INSTANT_LIVE_TEXT_FLAG_KEY = 'instant_live_text'
COMMIT_WAKE_FLAG_KEY = 'commit_wake'
BATCH_SCAN_PACE_FLAG_KEY = 'batch_scan_pace'
BATCH_CLEANUP_PACE_FLAG_KEY = 'batch_cleanup_pace'
BATCH_RESULT_ATTACH_RETIREMENT_FLAG_KEY = 'batch_result_attach_retirement'
END_LOCK_PRIORITY_FLAG_KEY = 'end_lock_priority'
BATCH_FOLLOWUP_RECENT_READ_FLAG_KEY = 'batch_followup_recent_read'
BATCH_FOLLOWUP_PUSH_FLAG_KEY = 'batch_followup_push'
RECOVERY_FRESH_DISPATCH_FLAG_KEY = 'recovery_fresh_dispatch'
MANUAL_END_LANDING_WAKE_FLAG_KEY = 'manual_end_landing_wake'
VENDOR_RECOGNIZER_ON_OPENED_APP_FLAG_KEY = 'vendor_recognizer_on_opened_app'
TITLE_AT_END_FLAG_KEY = 'title_at_end'
LIVE_WORDS_CASCADE_FLAG_KEY = 'live_words_cascade'
STAGE_QUEUES_FLAG_KEY = 'stage_queues'
FRESH_CLASS_FOR_NEW_AUDIO_FLAG_KEY = 'fresh_class_for_new_audio'
DECLARED_UNSUPPORTED_LANGUAGE_ROUTE_FLAG_KEY = 'declared_unsupported_language_route'
OUTLINE_KEEP_STORED_FLAG_KEY = 'outline_keep_stored'
LATE_ROLLOVER_UPLOAD_FLAG_KEY = 'late_rollover_upload'
LEAN_BUILDER_PASS_FLAG_KEY = 'lean_builder_pass'
OUTLINE_CONTEXT_ON_DEMAND_FLAG_KEY = 'outline_context_on_demand'
TOMBSTONE_CHECK_WRITTEN_ROWS_FLAG_KEY = 'tombstone_check_written_rows'
PENDING_AUDIO_CARD_FLAG_KEY = 'pending_audio_card'
SPEECH_FIRST_LID_FLAG_KEY = 'speech_first_lid'
GPU_PAST_HELD_HEAD_FLAG_KEY = 'gpu_past_held_head'
HELD_BACKLOG_SUMMARIES_FLAG_KEY = 'held_backlog_summaries'
ACCOUNT_ANALYTICS_ERASE_FLAG_KEY = 'account_analytics_erase'
PARAKEET_PHRASE_BOOST_FLAG_KEY = 'batch_parakeet_phrase_boost'
AUDIO_RESEND_FLAG_KEY = 'audio_resend'

# name -> what turning it on changes. Register here before using a name.
EXPERIMENTS = {
    BATCH_RESULT_ATTACH_RETIREMENT_FLAG_KEY: (
        'Bind staged Python results to their object generation and retire the reservation at attach. '
        'Off, new attachments leave result reservations to the staging reaper.'
    ),
    RECEIPT_LONG_POLL_FLAG_KEY: (
        'POST /v2/sync-local-files/receipts/wait exists: a client waits up to 20 s on several upload jobs and '
        'gets the finished ones together. Finished legacy and batch jobs leave a one-hour Redis note before '
        'publishing a wake. Only named jobs are read; the mobile app polls older jobs as a backstop. '
        'Off, the path returns 404 and neither notes nor wakes are written.'
    ),
    BATCH_FRAME_OUTCOMES_FLAG_KEY: (
        'A completed batch upload that carried capture-evidence claims reports frame_outcomes_v1 in its status '
        'result: text or empty per source-frame range, no verdict for a held, failed or unattributable unit. '
        'Intake and projection record the two small inputs on the intake row. Off, nothing is written or added.'
    ),
    END_OPEN_CONVERSATION_FLAG_KEY: (
        'POST /v1/conversations (every way of ending) also stores an owner-level cut for a v3 owner, at the End '
        'time the app sent (X-Omi-Ended-At) when plausible, else at arrival, and wakes the builder at once; the live '
        'builder starts a new conversation at each cut, whichever recording carries the speech, and speech from '
        'before the cut that lands later joins the ended conversation. An End also closes the recording row to '
        'later audio: the batch projection reads the Ends around an uploaded unit\'s first speech '
        '(manual_cuts.ends_around, two one-row reads) and the attach step leaves alone a recording row that began '
        'on the other side of an End, so audio recorded after the End starts a new recording row and audio '
        'recorded before it still joins the old one. Off, End cuts only through the recording it finalizes or '
        'the last recording that already landed, later audio becomes its own conversation, and an uploaded unit '
        'joins the nearest recording row whatever Ends lie between. The conversation an End closed carries that '
        'End\'s instant (v3_manual_cut_at) and the conversation reads serve it, so the app can find the result of '
        'an End that was answered before its conversation existed; off, the field is never stamped. An End whose '
        'speech has no stored text yet (still on the phone or in transcription) does not wait for it when it '
        'carries live words (live_tail, which arrives only with live_words_cascade): the End request keeps, with '
        'the stored End, the row attributes of the listening session\'s recording a conversation is built with '
        '(no content), and the builder pass the End wakes writes the ended conversation itself, an ordinary '
        'user-ended row with the End instant, the time range of the live words, no transcript and its summary '
        'owed (utils/conversations/v3/end_record.py). The summary stage then writes its notes from the live '
        'words alone, as live_words_cascade already adds them to a transcript. Stored text that lands later for '
        'the time before that End joins the same conversation, and its first landing owes one more summary '
        'pass, not counted as the one late rewrite, so notes, memories and tasks rest on the stored transcript; '
        'until then the row owes no conversation-created delivery. Off, or for an End without live words, an '
        'End with no stored text waits for it.'
    ),
    FAST_END_FEEDBACK_FLAG_KEY: (
        'A v3 conversation is shown as done (tile_state) as soon as its summary is stored, before folder '
        'assignment, memory extraction and the other derived effects of the same pass; those still run and '
        'still settle the processing obligation. The builder also publishes a wake when it commits an ended '
        'conversation with its outline and when the summary shows, and GET /v1/conversations/{id}/summary/wait '
        'holds a request until the step asked for (until=outline or until=summary) and answers with the '
        'conversation. Off, the row stays writing until the whole pass ends, nothing is published and the '
        'path is a 404.'
    ),
    END_BUTTON_BY_DEVICE_FLAG_KEY: (
        'The live builder stamps an open v3 conversation with the app install behind its latest speech '
        '(v3_capture_device_id, copied from that recording\'s client_device_id) and GET /v1/conversations/live '
        'serves it to the owner, so the app can offer End on a conversation this phone feeds whatever its '
        'listening connection carries. Off, the field is neither written nor served.'
    ),
    INSTANT_LIVE_TEXT_FLAG_KEY: (
        'Two server parts of showing new speech at once. (1) A speech write whose grouping wake is refused '
        'because this minute\'s task name is already taken (the task ran, is running, or is scheduled later in '
        'the minute) also enqueues one follow-up task at the end of its 15 s slot, so the text is grouped '
        'within about 15 s instead of at the owner\'s next scheduled wake. Each follow-up counts whether every '
        'live listen session of the owner reports its transcript hidden (utils/stt/demand_presence.py); with '
        'CONVERSATIONS_V3_LATE_FOLLOW_UP_PRESENCE_SKIP on (default off) no follow-up is enqueued then. '
        '(2) The open conversation carries '
        'v3_capture_device_id, as under end_button_by_device, so the app can show its own speech recognition '
        'under a conversation this phone feeds. Off, a refused wake enqueues nothing more. (3) A batch-only '
        'phone session whose audio arrives on the listen socket also streams it to Soniox from the moment the '
        'app reports its transcript on screen until it reports otherwise, with no dwell '
        '(routers/listen/watched_stream.py); the lines are sent to the phone only and never stored, so the '
        'record stays what batch makes of the audio. Off, a batch-only session opens no provider stream.'
    ),
    COMMIT_WAKE_FLAG_KEY: (
        'Batch pipeline, push in place of polling: everything that can be switched per account. (1) Commit '
        'wake. A GPU worker that commits a result to an owner\'s log tells the serving backend at once which '
        'owner it was (POST /v2/batch-pipeline/commit-wake, owner ids only, over the worker\'s existing OIDC '
        'channel), and the backend walks that owner\'s log and writes the result into the conversation without '
        'waiting for the next serving sweep (10 s tick). A walk that meets a busy owner claim is retried after '
        '0.5, 1, 2 and 4 s, then left to the sweep. A commit made by a serving maintenance pass, for which no '
        'worker sends a wake, asks the in-process owner drain for that owner. (2) Head-wait timer. A result '
        'that is ready behind an earlier unit of the owner with no result yet commits once it has been ready '
        'for the head wait (60 s); the GPU worker refused for that reason alone tries the owner again when the '
        'wait ends (one timer per owner, held in memory, bounded, spread over two seconds, two drains at a '
        'time, a failed drain retried twice), and sets the same timer two seconds after a drain that failed '
        'outright after publication. The rule that decides the commit is unchanged. (3) Gone-head skip. A '
        'ready result does not wait the head wait behind earlier units of the owner that cannot get a result '
        'within it: a dead unit, a queued or retrying unit not due for longer than the wait, or a unit '
        'admitted a day ago that has also gone that long on its own clock without a result (due, or its '
        'lease expired, a day ago; a vendor-route unit about to be sent again is not one). A unit on a GPU '
        'or in a vendor call right now, and a privacy-blocked unit, always keep the wait. Every earlier pending unit must be one of those: read '
        'once outside the commit transaction, then each read again inside it. The skipped units append later '
        'as late_capture, exactly as after the wait. (4) Closing retry. A follow-up attempt a walk asked for '
        '(owed or targeted) that ends retry, claim_busy or timeout is tried again by the same serving process '
        'after about 2, 6 and 15 s (each stretched by up to half; a timeout once, after the longest), '
        'through the ordinary follow-up queue, so '
        'it takes the same slots, segment claim and receipt fences; at most 256 rows wait per process. '
        'Blocked and incomplete attempts and discovered rows are not retried. Every push is a hint held in '
        'memory: a lost one is found '
        'by the scans as before, and every fence of the projection and of the merge transaction is unchanged. '
        'Off, the worker sends nothing, the endpoint accepts nothing, no timer is set, every unready head '
        'makes later results wait and a failed closing attempt waits for the follow-up discovery read. What '
        'cannot be switched per account is rule batch_scan_pace.'
    ),
    BATCH_SCAN_PACE_FLAG_KEY: (
        'Batch pipeline, the serving scans: one switch for every account, because a scan page holds rows of '
        'all accounts and its pace cannot differ between them. It is read once per process and counts as on '
        'only when the rule admits everyone (active, 100 %, nobody denied); an allow list alone does not '
        'switch it. The interval below is 300 s unless the rule\'s payload names another one, '
        '{"interval_seconds": N} with N from 10 to 900; any other payload, or a value outside those bounds, '
        'keeps 300. On: (1) the projection sweep reads its old stock (the main cursor over every pending row '
        'and the finish page) at most once per interval per process; its read of the newest commits still runs '
        'on every pass with the same size, so a freshly committed row is offered as before, with or without a '
        'commit wake; a pass whose newest-commits read fails or is off reads whole pages, and a new process '
        'reads the stock on its first pass. (2) The follow-up scan reads its discovery page at most once per '
        'interval per process, unless BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS is set: a set '
        'value decides for that process, and an explicit 0 reads every pass. (3) While that read is paced, the rows a walk just wrote start their follow-ups '
        'without waiting for it, and the per-owner drain starts the follow-ups it owes at once. Nothing '
        'durable changes. Meant to follow commit_wake for every account. Off, the sweep reads everything on '
        'every pass and the follow-up scan follows its setting alone (unset: every pass).'
    ),
    END_LOCK_PRIORITY_FLAG_KEY: (
        'A user\'s End goes first on the account\'s builder lock (utils/conversations/v3/end_priority.py). The '
        'End\'s builder task (the user lane) that finds the lock held by another pass of the same account waits '
        'for it, for at most 8 s with a claim attempt every 1 s, instead of answering busy at once and leaving '
        'the retry to the queue\'s backoff; while it waits it keeps a short-lived Redis key that says an End is '
        'waiting for this account. A background pass of the same account reads that key before each outline model '
        'call and, when it is set, stops there the way a pass that lost a race does: it commits nothing, '
        'schedules the next-minute wake and releases the lock; the outlines it already paid for stay stored, and '
        'the End\'s pass, which plans the whole account, takes over. At most 4 passes of one account step aside '
        'per 60-second window starting at its first yield. Later yields do not extend it. A Redis fault means '
        'nobody is waiting for the background pass, and a wait without the key on the failed step '
        'for the End. The lock itself, what a pass writes and the busy answer after a wait that ran out are '
        'unchanged. Off, the End\'s task answers busy at once and no pass reads the key.'
    ),
    BATCH_FOLLOWUP_RECENT_READ_FLAG_KEY: (
        'Batch pipeline, the follow-up scan split by age: one switch for every account, read like '
        'batch_scan_pace (on only when the rule admits everyone). On: the serving maintenance leader, and '
        'only a process that really holds that lease, also reads the unfinished rows committed between 90 s '
        'and 15 minutes ago (two pages of 100 per pass, at most one read per 10 s, in commit order, starting '
        'again at the old edge when it reaches the young one), offers each row once and hands it to the '
        'ordinary follow-up attempt, ahead of the rows the cursor found and never ahead of a row a wake, a walk '
        'or a retry of that process named. Only the periodic serving pass makes the read, and the lease is '
        'checked again right before it. A row whose attempt answers incomplete or blocked is not offered again; one '
        'whose attempt broke (retry, timeout), or met another process\'s claim (claim_busy, offered again '
        '150 s later), is offered up to three times in all. A new leader starts at the old edge with an empty '
        'memory. The cursor over the whole stock is unchanged and stays on every process, paced by '
        'batch_scan_pace or its setting; this read is what finds a lost follow-up within minutes while that '
        'cursor is slow. The page is the cursor\'s own query (same states, order and index), started at a '
        'commit time. With leases switched off or the lease store failing nobody runs the read. Nothing is '
        'durable. Off, no process makes the read.'
    ),
    BATCH_FOLLOWUP_PUSH_FLAG_KEY: (
        'Batch pipeline, two pushes of the follow-up step, per account. (1) A walk that stops on a duplicate '
        'unit because its source row is not ready yet (alias_wait) asks at once for the follow-up of that '
        'source row, as a targeted attempt in the same process: at most one request per source row per 30 s '
        'and three per 10 minutes. (2) When the attempt for such an awaited source row leaves the row '
        'ready, the process asks its owner drain for one walk of that owner, so the duplicate and every '
        'unit behind it are written without waiting for a sweep pass; an attempt that finds the row claimed '
        'by another process asks for the walk 3 s later instead. One walk request per awaited row, plus at '
        'most three more when an upload of that owner closes while the duplicate still waits, so a walk and '
        'a follow-up cannot keep calling each other. Both are hints held in memory (4,096 rows): a lost '
        'one is found by the sweep as before, and every claim and fence of the walk and of the attempt is '
        'unchanged. Off, the duplicate waits for the next sweep pass that walks its owner.'
    ),
    RECOVERY_FRESH_DISPATCH_FLAG_KEY: (
        'A batch unit a GPU worker refused (a language Parakeet cannot serve, an empty answer) is handed to the '
        'paid recovery recognizer within seconds: with BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS set, a pass '
        'of its own on the serving backend (every 5 s, beside the recovery sweep) reads the units admitted inside '
        'that window that still wait for a recovery intent, oldest first, and dispatches those of admitted '
        'owners. The sweep of every quarantined unit in document order is unchanged and still reaches every '
        'unit. Every fence of the recovery is unchanged (prepare, wake lease, the paid-once start). Off, or with '
        'the window unset, a refused unit waits until the document-order sweep reaches its id.'
    ),
    MANUAL_END_LANDING_WAKE_FLAG_KEY: (
        'When the v3 builder holds a manual End for batch transcripts, it remembers the awaited recordings '
        'in an expiring Redis hint. Their first batch projections can dispatch one immediate builder wake per '
        'cut when the last awaited recording lands. Ordinary timed wakes still cover missed signals. Both arms '
        'measure the wait after landing. Off, the projector does not dispatch a cut-named wake.'
    ),
    VENDOR_RECOGNIZER_ON_OPENED_APP_FLAG_KEY: (
        'WebSocket /v4/live-words exists (routers/listen/live_words.py): while the phone app is in front and '
        'capturing, it sends a copy of the audio there, the audio goes to Soniox and the words come back as '
        'lines for display, timed in seconds of audio from the connection\'s first frame. Nothing is stored, no '
        'text is logged, no conversation, recording row or plan allowance is touched; one connection per account '
        'and app install. Silence keeps the connection: after 20 s without audio only the provider stream is '
        'closed and the next audio dials a new one, and the connection itself closes after 10 minutes without '
        'audio. The page-only stream of instant_live_text part 3 '
        '(watched_stream.admitted) answers no while this is on, so one phone never has two provider streams. '
        'The open conversation also carries v3_capture_device_id, as under end_button_by_device, so the app can '
        'show the merged live words under a conversation this phone feeds. Off, the endpoint refuses every '
        'connection.'
    ),
    TITLE_AT_END_FLAG_KEY: (
        'An open conversation is not named before it ends: the live-title step (one model call once an open '
        'conversation holds three minutes of speech) is skipped, nothing is claimed or written for it, and the '
        'conversation gets its title from the outline when it ends. A title already published on an open row is '
        'left as it is. Off, CONVERSATIONS_V3_LIVE_TITLE alone decides, as on main.'
    ),
    LIVE_WORDS_CASCADE_FLAG_KEY: (
        'Needs vendor_recognizer_on_opened_app, and end_open_conversation for parts 2 and 3 (the tail is kept '
        'with the End that experiment stores). (1) /v4/live-words accepts a text message {"type":"end"} and '
        'starts a new line at that point of the audio, so one display line never spans a user End. (2) POST '
        '/v1/conversations accepts live_tail: the live words the phone was showing for the '
        'conversation being ended (words with times, plain text, at most 600 words and 6,000 characters, checked '
        'and bounded on arrival). It is kept, encrypted, with the stored End (end_open_conversation) and nowhere '
        'else: never in a conversation, a recording row or the transcript. (3) When the conversation that End '
        'closed is summarised, the notes prompt gets the stored transcript plus the tail words no stored line '
        'covers in time, and the number of tail words used is stamped on the conversation before the notes are '
        'written (v3_summary_tail_words); the late-speech rewrite rule counts new stored words only beyond that '
        'number, and a summary pass still running when such speech lands settles instead of starting again '
        '(v3_tail_absorbed), so batch landing the same speech does not write a second summary. This is a deliberate, bounded '
        'exception to "client-authored text is display only": phone-authored words reach the summary prompt, '
        'and only there, so the notes (title, summary, proposed action items) can reflect them. Off, the message is ignored, live_tail is dropped unread, nothing is stored and the '
        'summary and the rewrite rule are the baseline.'
    ),
    STAGE_QUEUES_FLAG_KEY: (
        'A rollout switch, not a behaviour change: it only chooses where the next stage of an account\'s '
        'conversation work runs (utils/conversations/v3/handoff.py is its one reader). On, the grouping task '
        '(grouping, outline and title, queue conversations-v3) enqueues one task per owed summary to '
        'conversations-v3-summary instead of writing the summaries itself (the rewrite of an automatic '
        'conversation\'s summary goes to conversations-v3-memory, the lowest priority, and a user-ended '
        'conversation\'s summary to conversations-v3-user); a summary leaves memory extraction '
        'owed on the conversation (v3_memory_pending) and a task on conversations-v3-memory does it; and a wake '
        'that carries a user End goes to conversations-v3-user, where one task groups the account and writes the '
        'summary of the user-ended conversation back to back. An enqueue that fails (a queue that does not exist '
        'yet included) runs the stage in the current task, counted as a fallback. Handlers never read the switch: '
        'they do whatever is owed, so switching an account either way strands nothing. Off, every stage runs '
        'inside the grouping task on the shared queue, as before.'
    ),
    FRESH_CLASS_FOR_NEW_AUDIO_FLAG_KEY: (
        'A phone upload that the sync lanes file as backfill (no server capture proof) and whose audio is at '
        'most 10 minutes old (FRESH_CAPTURE_LAG_SECONDS, the age the upload route already computes) has its '
        'new GPU units served with the fresh class instead of the recent one: the job row carries priority 0 '
        'and admitted_priority 1 (utils/batch_pipeline/fresh_class.py is the one reader, called from batch '
        'intake). Only the class the scheduler serves changes. The sync lane, compute admission, fair-use '
        'metering, the enrichment queue binding and the upload hold all still read the admitted class or the '
        'lane. The promotion covers the first wait: a unit that is held, deferred or retried rejoins as '
        'recent. It pauses while the fresh ring holds 600 or more waiting units (one count per 30 s per '
        'process) and resumes under 300. That bounds what the rule adds to the fresh ring; a unit that is '
        'fresh without the rule shares the ring with the promoted ones and can wait behind them. An '
        'unreadable count means no promotion. Vendor-route uploads, automatic releases, repair re-drives '
        'and uploads held to be combined are never promoted. The upload age is counted from the start of '
        'its oldest file, so one long file, or a new file sent with older ones, is older than the bar as a '
        'whole. In such an upload a unit is served fresh when its own audio ended at most 10 minutes before '
        'admission, not after it, and its capture clock is not flagged untrusted; the other units stay '
        'recent. The same pause applies. Off, every such upload is queued as recent, as before.'
    ),
    BATCH_CLEANUP_PACE_FLAG_KEY: (
        'Batch pipeline, finished-artifact cleanup (utils/batch_pipeline/cleanup_pace.py, SCA-8001): the rows per '
        'second the serving maintenance leader may delete, one value for every account. It counts only when the '
        'rule admits everyone, and the value is the payload: {"rows_per_second": N} with N from 0 to the shipped '
        'keep-pace value, 0 stopping cleanup within one pass; or {"rows_per_second": N, "until": "<UTC time>"} with '
        'N up to the ceiling until that time, at most 14 days ahead. Absent, below 100 %, unreadable, malformed, '
        'expired or out of bounds: the shipped keep-pace value. Nothing durable depends on the value.'
    ),
    SPEECH_FIRST_LID_FLAG_KEY: (
        'Native-record language proof hears speech, not silence (utils/batch_pipeline/record_language.py). Each 30 s '
        'window with less than 1 s of strict-VAD speech is skipped instead of probed, so a silent stretch can no '
        'longer refuse the whole unit to und, the worker barrier and multilingual vendor recovery. Every window '
        'with speech must still pass both classifiers. Quarantine recovery (utils/batch_pipeline/quarantine_recovery.py) '
        'closes a unit whose strict-VAD speech, worker VAD and census are all under the same 1 s floor as no '
        'recoverable speech (words_provider strict_vad_speech_floor) with no vendor call. Off: every window of the '
        'timeline is probed, any failure freezes the unit und, and recovery sends any unit with speech to Velma multi.'
    ),
    DECLARED_UNSUPPORTED_LANGUAGE_ROUTE_FLAG_KEY: (
        'Batch upload intake, for a multilingual-profile user only (config/batch_pipeline_language.py '
        'pin_untrusted: not in single-language mode, recent live speech in a language batch Parakeet cannot '
        'transcribe). When the declared language of the upload (the conversation\'s, else the user\'s) is itself a '
        'known language Parakeet cannot serve, it stays the declaration and the inherited language, so the '
        'upload is admitted on the vendor route (policy.stt_route provider, provider_reason '
        'unsupported_language) with no language probe and none of its units is leased to a GPU worker. A '
        'supported or unknown declaration is still dropped and classified on audio. Serving intake and shadow '
        'intake decide through one helper (unsupported_declaration_kept). Off, every declaration of such a user '
        'is dropped: the upload is admitted as multi on the GPU route, each unit is probed, and a unit the probe '
        'names unsupported is refused by the worker and waits for the recovery sweep.'
    ),
    OUTLINE_KEEP_STORED_FLAG_KEY: (
        'A live builder or on-open pass keeps the stored outlines of stretches it did not visit, instead of '
        'replacing the stored list with only the stretches it loaded. A later pass that loads such a stretch '
        'again with the same lines and the same prompt reuses the stored outline instead of paying for the same '
        'model call (and, on a third visit, instead of taking the fallback outline, since a cache key gets two '
        'model attempts). Kept: successful model outlines only (no failed outline, no '
        'timing preview), newest first, within 128 rows and 256 KiB. The cache key is unchanged, so a stretch '
        'whose lines, prompt or context changed is outlined again as before. Off, a pass that is not partial '
        'writes only the outlines of the stretches it visited, as on main.'
    ),
    LATE_ROLLOVER_UPLOAD_FLAG_KEY: (
        'Accept audio over an hour old that the phone still sends under the first session of a recording that silence '
        'has split (utils/batch_pipeline/late_rollover.py), for accounts in Go custody. Only what no conversation holds '
        'is transcribed, into a conversation of its own. Off, the upload is refused as before, with no added read.'
    ),
    LEAN_BUILDER_PASS_FLAG_KEY: (
        'The live builder pass (utils/conversations/v3/service.py reconcile, not on-open, not backfill) reads and '
        'writes its own bookkeeping less often. It stores the same conversations: every change is to how the pass '
        'fetches documents or keeps its lease, never to what it plans or commits. (1) The back-off state is read '
        'inside the transaction that takes the builder lease, and that copy of the lease document serves the load, '
        'instead of two more reads of it. (2) The lease is renewed only once a third of its 240 s has passed, '
        'instead of before every stretch and before the commit; the commit and every other lease-fenced write '
        'still check the token and the expiry. (3) The pending recording rows the terminal-marker scan read seed '
        'the load instead of the same query run again, and with no terminal marker on that page the fenced clear '
        'transaction (a read of the lease and of the deletion marker) is not run. (4) Source recording rows of a '
        'closure round and planned ids outside the closure are fetched in batched reads instead of one read each. '
        'Off, the pass is unchanged.'
    ),
    OUTLINE_CONTEXT_ON_DEMAND_FLAG_KEY: (
        'The outline step reads the account background for its prompt (profile, bound people, the day\'s earlier '
        'titles: up to 53 documents) only when a stretch needs a model call. A stored outline also carries a key '
        'of what was said alone (the stretch\'s lines and the conversation before it), and a stretch is first '
        'looked up by that key; a stretch found that way keeps its outline and its stored fingerprint, and one '
        'that is not ready for an outline is shown without one, both without the background read. Prompts, '
        'fingerprints and the attempt budget of a stretch that does get a model call are unchanged. One '
        'difference in outcome: an outline whose lines are unchanged is kept when only the background changed '
        '(an earlier conversation renamed, the profile edited); off, that stretch is asked about again. Off, '
        'the background is read on every pass that has a stretch and outlines match by fingerprint only.'
    ),
    TOMBSTONE_CHECK_WRITTEN_ROWS_FLAG_KEY: (
        'The live builder\'s commit looks up a deletion tombstone only for conversations it is about to write '
        '(and for absorbed, retired and settled ones, as before), not for planned conversations it leaves '
        'unwritten because they equal what is stored. No tombstoned conversation is ever written, as before. '
        'One difference in outcome: a pass that planned an unchanged conversation whose tombstone already '
        'exists commits its other rows instead of parking the owner on target_deleted. Off, every planned '
        'conversation is looked up.'
    ),
    PENDING_AUDIO_CARD_FLAG_KEY: (
        'The first default Home page of the phone app (GET /v1/conversations, X-App-Platform ios or android) '
        'carries one unstored row, status processing and tile_state transcribing, while the owner has audio '
        'on the server that is not transcribed yet: batch units without a result, captured in the last 2 hours, '
        'at least 60 s of audio in one stretch whose last unit ended at least 120 s ago, from the moment '
        'it is queued, not held by the allowance. The row is left out when one of the '
        'owner\'s conversations, listed or hidden, covers that time, or an open one\'s last speech is within '
        '5 minutes of it. GET /v1/conversations/{id} answers the same row for its id (one id per owner) from '
        'the same decision, so the app keeps it until the list would drop it. One indexed read of the '
        'owner\'s pending units per such page or read by id, and one bounded read of the owner\'s recent '
        'conversations only when a stretch qualifies. Nothing is stored. Off, nothing is read and Home shows '
        'nothing for that audio until its transcript lands.'
    ),
    GPU_PAST_HELD_HEAD_FLAG_KEY: (
        'Batch merge (utils/batch_pipeline/merge.py). When an owner\'s merge head is a ready vendor-route result '
        'held as provider backlog, a ready GPU result behind it that has been ready for the head wait (60 s) '
        'commits past it. Every earlier pending row is read again in the commit transaction and must be dead or '
        'held provider backlog, as for the dead-head bypass. Fresh work keeps its first turn, and the catch-up '
        'depth hold, record siblings, the engine pin and the privacy fence still decide. The passed rows keep '
        'their places and append later as late_capture. Off, GPU results wait behind a held head until the head '
        'itself is released.'
    ),
    HELD_BACKLOG_SUMMARIES_FLAG_KEY: (
        'Give new held legacy conversations of paid owners one bounded, first-party, summary-only summary past '
        'the 72 h age gate. Each attempt needs a privacy-fenced claim that commits a prepaid charge against the '
        'held_summary_credits campaign ceiling, at most two per revision. Off stops new charges at once. Never '
        'unparks history, appends or v3 recordings.'
    ),
    ACCOUNT_ANALYTICS_ERASE_FLAG_KEY: (
        'After an account deletion has finished, ask PostHog to delete the person with the events and recordings '
        '(services/users/account_analytics_erasure.py). Off, nothing is sent: the finished deletion waits and is '
        'looked at again every 6 hours.'
    ),
    PARAKEET_PHRASE_BOOST_FLAG_KEY: (
        'Batch GPU Parakeet phrase boosting per owner (SCA-9157; utils/batch_pipeline/admission_vocabulary.py). A worker '
        'with BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED armed asks /authorize-compute for vocabularies; an owner '
        'the rule admits gets up to 100 of their explicit, learned and People spellings (about 3 document reads per '
        '15 minutes fleet-wide) and that owner\'s windows decode boosted. Off, the owner gets the empty entry with no '
        'read, so the worker forgets any phrases it held and decodes that owner exactly as before.'
    ),
    AUDIO_RESEND_FLAG_KEY: (
        'GET /v2/sync-local-files/audio-resend lists the stretches of time whose saved sound the server asks this '
        'account\'s phone for, and POST /v2/sync-local-files/audio-resend/{window_id} takes the phone\'s files for one '
        'of them (utils/batch_pipeline/resent_audio.py). Sound is stored only where it reproduces the key of a piece '
        'that was already transcribed, in that piece\'s own conversation. Nothing is transcribed, no conversation is '
        'created and no allowance is used. Off, both paths return 404 and nothing is read or written.'
    ),
}


_resolver: Callable[[str, str], bool] | None = None
_warmer: Callable[[str], Awaitable[Any]] | None = None
_rule_warmer: Callable[[str, str], Awaitable[Any]] | None = None
_everyone: Callable[[str], bool] | None = None
_rule_active: Callable[[str], bool] | None = None
_everyone_payload: Callable[[str], str | None] | None = None
_admitted_rules: Callable[[str, tuple[str, ...]], frozenset[str] | None] | None = None
_everyone_warmer: Callable[[str], Awaitable[Any]] | None = None


def configure_resolver(
    resolver: Callable[[str, str], bool] | None,
    warmer: Callable[[str], Awaitable[Any]] | None = None,
    rule_warmer: Callable[[str, str], Awaitable[Any]] | None = None,
    everyone: Callable[[str], bool] | None = None,
    rule_active: Callable[[str], bool] | None = None,
    everyone_payload: Callable[[str], str | None] | None = None,
    admitted_rules: Callable[[str, tuple[str, ...]], frozenset[str] | None] | None = None,
    everyone_warmer: Callable[[str], Awaitable[Any]] | None = None,
) -> None:
    """Bind the flag store read: ``resolver(key, uid)`` answers whether the rule admits the account,
    ``everyone(key)`` whether it admits every account, ``rule_active(key)`` whether it is active at all,
    ``everyone_payload(key)`` the rule's payload while it admits every account, ``admitted_rules(uid,
    keys)`` which of the rules admit the account, from one read (None: not known)."""
    global _resolver, _warmer, _rule_warmer, _everyone, _rule_active, _everyone_payload
    global _admitted_rules, _everyone_warmer
    _resolver, _warmer, _rule_warmer, _everyone, _rule_active = resolver, warmer, rule_warmer, everyone, rule_active
    _everyone_payload = everyone_payload
    _admitted_rules, _everyone_warmer = admitted_rules, everyone_warmer


def selected() -> frozenset[str]:
    return frozenset(item.strip() for item in os.getenv(ENV, '').split(',') if item.strip())


def _check(name: str) -> None:
    if name not in EXPERIMENTS:
        raise KeyError(f'unregistered reliability experiment: {name}')


def enabled(name: str, uid: str | None = None) -> bool:
    """True when ``name`` is on for ``uid``: its flag store rule admits the account, or the local override names it."""
    _check(name)
    names = selected()
    if name in names or 'all' in names:
        return True
    if not uid or _resolver is None:
        return False
    try:
        return _resolver(name, uid) is True
    except Exception:
        return False  # A switch never fails the path it guards.


def enabled_together(names: tuple[str, ...], uid: str | None) -> tuple[bool, ...] | None:
    """``enabled`` for several names that decide one thing together, all from one read of the store: two single
    answers can come from different reads. None while that is not known, so a caller that spends money can wait: not
    read yet, not readable for minutes, or a malformed rule."""
    for name in names:
        _check(name)
    overrides = selected()
    if 'all' in overrides or not uid or _admitted_rules is None:
        return tuple(enabled(name, uid) for name in names)
    try:
        admitted = _admitted_rules(uid, names)
    except Exception:
        admitted = None  # A switch never fails the path it guards.
    if admitted is None:
        if overrides.isdisjoint(names):
            return None
        admitted = frozenset()  # A local stack with the override has no flag store.
    return tuple(name in overrides or name in admitted for name in names)


def enabled_for_everyone(name: str) -> bool:
    """True when ``name`` is on for every account: its rule is active at 100 % with nobody denied, or
    the local override names it. For a choice a process makes once for all accounts (a scan's pace),
    which must not be made while some account is still on the baseline."""
    _check(name)
    names = selected()
    if name in names or 'all' in names:
        return True
    if _everyone is None:
        return False
    try:
        return _everyone(name) is True
    except Exception:
        return False  # A switch never fails the path it guards.


async def warm_everyone(name: str) -> None:
    """Learn off the event loop whether ``name`` is on for every account, so the check that follows knows."""
    _check(name)
    if _everyone_warmer is not None:
        try:
            await _everyone_warmer(name)
        except Exception:
            pass


def payload_for_everyone(name: str) -> str | None:
    """The payload (JSON text) of ``name``'s rule while that rule admits every account, else None.

    For a value a process uses for all accounts at once (a scan's interval), read through the same
    "admits everyone" read as ``enabled_for_everyone``. The local override switches a name on without
    a rule, so it carries no payload."""
    _check(name)
    names = selected()
    if name in names or 'all' in names or _everyone_payload is None:
        return None  # The override's interval is the default, whatever a reachable flag store holds.
    try:
        payload = _everyone_payload(name)
    except Exception:
        return None  # A switch never fails the path it guards.
    return payload if isinstance(payload, str) and payload else None


def running(name: str) -> bool:
    """True while ``name`` is being run for anyone: an active flag store rule at any percentage, or the local
    override. Lets an experiment measure its control arm only while it runs."""
    _check(name)
    names = selected()
    if name in names or 'all' in names:
        return True
    if _rule_active is None:
        return False
    try:
        return _rule_active(name) is True
    except Exception:
        return False  # A switch never fails the path it guards.


def any_enabled(uid: str | None, *names: str) -> bool:
    """True when at least one of several registered experiments that share a code path is on for ``uid``."""
    return any([enabled(name, uid) for name in names])


async def warm(uid: str | None, key: str | None = None) -> None:
    """Learn the account's rules off the event loop, so the checks that follow do not miss a first read."""
    overrides = selected()
    if uid and _warmer is not None and 'all' not in overrides and key not in overrides:
        try:
            if key is not None and _rule_warmer is not None:
                await _rule_warmer(uid, key)
            else:
                await _warmer(uid)
        except Exception:
            pass


def unknown() -> frozenset[str]:
    """Selected names that no code reads: a typo would otherwise silently test the baseline."""
    return selected() - set(EXPERIMENTS) - {'all'}
