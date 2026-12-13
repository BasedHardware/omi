# Conversations v3: cleaner transcripts and fewer junk cards (deterministic rules only)

The Pipeline Lab hill-climb of 2026-12-09 scored v3 day replays on card cleanliness. This change ships the
deterministic winners. It adds no LLM prompt change, and outline and notes cache keys are unchanged. Every rule
works on the card projection or the write-time Home visibility. Recording segments, audio and stored identity
decisions are never rewritten.

## What changes

**Transcript projection** (`planner.build`, under `CONVERSATIONS_V3_QUALITY_GUARDS`, via
`v3/quality_guards.project_segments`):

- Script loops: an unspaced-script phrase (Han, kana, Hangul, Thai) of 3+ characters repeated 3+ times with no
  clause punctuation between the copies collapses to one copy (`pre_filter.collapse_script_loop`).
- Script islands: a positively non-owner (``speaker_identity_status='not_user'``, or ``'no_match'`` when a
  resolved ``speaker_resolution`` compared the owner voiceprint), not manually labelled segment that is 80%+
  unspaced script at under 1.5 script characters a second is left out of a card whose other speech is 90%+ Latin
  script and whose language is not CJK or Thai. Unresolved segments (``unknown``, ``ambiguous``, or ``no_match``
  without owner comparison) stay untouched (#27687). The legacy sync provider writes these over non-speech.
- Cross-speaker echo trim: two adjacent non-owner segments in one scope with different diarizer labels are one
  utterance heard twice when their times truly overlap (`ECHO_GAP = 0.0`), their starts are within 2 s, and one
  repeats a run of 5+ words of the other. The echo is dropped, or the shared run is trimmed from the later
  segment when 3+ of its own words remain. Owner speech, short agreements and a restatement after any silence
  are kept.

**Sync repeats** (`CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE`):

- Clock offset (`v3/sync_offset.py`): the offset of each sync recording is estimated from unique 8-word anchor
  phrases. At least two anchors must agree within 5 s, and the estimate is a local median, so drift is followed.
  The sync instants are corrected before the unchanged 10 s matcher runs. With fewer anchors, nothing changes.
- Re-hide (`sync_repeats.stored_segments`): a finished card that stored a sync copy whole, before its covering
  capture landed, hides or trims that copy against the covering lines of its own window and any covering segments
  the user deleted from their recording (``deleted_spans``), so deleting a live segment never resurrects its sync
  copy. A stored sync line can only shrink. User edits, collapsed loops and paired receipt copies are not touched.

**Home visibility**:

- `admission.home_hide_reason` (`CONVERSATIONS_V3_QUALITY_GUARDS`): a card with no owner speech whose words are
  sparse, script-inflated utterances is hidden whatever its title when it is under 60 words. It is also hidden
  when it is under the Home minimum (150) and the outline called it background. The first rule replaces the
  title-only check. One condition covers both cases.
- `visibility.with_short_beside_hidden` (`CONVERSATIONS_V3_HOME_FRAGMENT_FILTER`, only while
  `CONVERSATIONS_V3_HOME_LIST_SHORT` lists shorts) runs these steps in order:
  1. `hide_short_beside` (unchanged).
  2. `hide_fragments` hides listed shorts under 20 own words. It also hides zero-owner shorts that carry the
     title of a media card within 5 minutes.
  3. `hide_short_chains` keeps one listed short per chain of shorts planned within 5 minutes of each other: every
     member that carries action items, else the one with the most words.

  Manual ends and cards that carry action items are never hidden. Stored rows that this pass does not plan never
  take part.

**Late speech and sections** (structural, no switch):

- Multi-burst late absorb (`v3/late_absorb.py`): sync audio often lands in several bursts. A published card whose
  first late rewrite is spent still takes a later burst, line to line within 5 minutes or inside its own span.
  The transcript is appended without a notes call. The card earns a second and final notes rewrite only when the
  words appended since the last rewrite reach max(100, 25% of the card). The base of that count is stored on the
  card (`v3_rewrite_base_words`), so no process-local state is read.
- Section clip (`v3/section_clip.py`): each outline section is anchored to the line it starts on when the window
  is planned. A card keeps only the sections anchored on its own lines, so a fragment no longer shows the
  sections of the whole event.

**Lab only**: six new day-replay scorecard keys in `testing/pipeline_lab/quality_metrics.py`. The 55 prior keys
are byte-identical.

## Implicit state and invariants

- Every rule is pure and reads only the planned window, the loaded recordings and the existing rows. No new
  Firestore reads, writes or LLM calls are added. Multi-burst absorb removes notes calls: the
  `multi_burst_late_sync_joins_published_card` scenario goes from two cards and 17 LLM calls to one card and 13.
- Owner speech is never dropped, trimmed or hidden by any of these rules. A manual end stays on Home.
- Each hide keeps its stored reason (`below_word_minimum` and similar), so delivery and notes eligibility do not
  change.

## Rollback

- Set `CONVERSATIONS_V3_QUALITY_GUARDS`, `CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE` or
  `CONVERSATIONS_V3_HOME_FRAGMENT_FILTER` to `off`. Each switch restores the previous behaviour on the next
  projection of a stretch.
- Rows that are already hidden stay hidden until their stretch is rebuilt. Likewise, once a finished row has been
  rewritten with a re-hidden or trimmed sync copy, setting ``CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off`` keeps the
  rebuilt row as stored until the stretch is re-derived from its recordings.
- Multi-burst absorb and section clip have no switch. Roll them back by reverting this change. Cards that already
  absorbed a burst keep it.

Tests: `test_conversations_v3_quality_guards.py`, `_script_islands`, `_sync_offset`, `_sync_rehide`,
`_sync_repeats`, `_home_fragments`, `_short_beside`, `_late_absorb_rewrites`, `_late_speech_absorb`,
`_section_clip`, `test_pipeline_lab_quality*.py` and `test_conversations_surgical_daily_synthesis.py`. Scenarios:
`multi_burst_late_sync_joins_published_card` (new) and `late_sync_inside_concurrent_finished_card` (it now
expects the second late burst to join the published card).
