# One card per wear stretch, and less junk on Home

Owner feedback for December 7 to 13 found one continuous session spread over 4 to 18 cards, eleven minutes of
"Takk." on a card, a cough between Japanese fragments listed on Home, short cards carrying a summary of a different
talk, product videos listed as conversations, and agent instructions repeated as "Follow-ups mentioned". Five
deterministic rules in the [conversations v3](../conversations-v3.md) builder address them. Each rule is on by
default and has its own kill switch. Every rule is read on each pass, so an env change takes effect on the next pass.
None of them adds a model call or changes the outline prompt.

## A continuation joins its locked card (`CONVERSATIONS_V3_ONE_STRETCH_MERGE`)

`planner._join_sitdown` already joins neighbouring conversation chapters of one stretch. Splits remained across a
lock. A card locks before the rest of its stretch lands, because batch and sync transcripts arrive minutes late.
`preserve_finished_windows` then made the unowned tail of the same planned window a new card, usually with the same
title. Late speech before or inside a published card already joined it (`late_absorb.absorb_unowned`).
`planner._join_trailing` now does the same for speech after the card, under these conditions:

- the planned window is a `conversation`, and either it is finished or the tail's speech ended at least the silence
  boundary (5 min) ago. A late sync settles from its landing, so its window is still open when it lands; without
  this it would open its own card and lock beside the earlier one;
- the window comes from a real outline: a window the outline failed to plan (`outline.fallback`, one window for the
  whole stretch) never joins, since a later outline splits it and a join would make the failure permanent;
- the card is a locked `conversation` whose outline also called it one, with no End, and is less than a day old;
- the card is not a device-sync card (all its sources device-sync files on one device clock:
  `late_sync.device_clocked`). There `late_sync.extend_tail` alone decides which later file continues it: a
  touching edge or a same-device burst. A file from another device, a live landing or a paused file stays its own
  card, and the settle-older hold (#26771) owns the paused file. A live or batch-live card still takes a late sync
  tail, which `extend_tail` never joins;
- on a card with an estimated (untrusted) clock, the tail shares the card's clock anchor (`late_sync.can_prepend`,
  the same test late speech before a card takes);
- the tail joins line to line while each pause is shorter than the silence boundary (5 min). A run that reaches
  speech still being spoken joins none of it: joining its older half would leave the rest to open a second card in
  the middle of a recording;
- the tail never runs past another card's start, over a line another row owns, or more than 90 minutes from the
  card's start, and never joins a card already past the main size budget (`v3_size_extended`).

A short late piece within the silence boundary of a card in the same planned window now joins that card instead
of becoming a short card that `visibility.hide_short_beside` hides beside it. Three lab scenarios that pinned the
split (`home_short_before_full`, `home_settled_card_keeps_its_place`, `sync_safety_copy_japanese_batch_late`) now
expect one card; `sync_second_file_five_minutes_later_unlisted` (two device-sync files) keeps main's two cards. `home_short_beside_conversation` runs with
the switch off, so `hide_short_beside` stays covered for every fragment the join cannot take: an ended or day-old
card, a fallback window, or the switch off.

A joined tail rewrites the notes only when it is large enough for `late_absorb.late_rewrite` (100 words or 10% of
the card), the same budget as late speech before a card. Duplicate tail cards published before this change stay as
they are.

The card grows (`_absorbed_late`) and takes its late notes rewrite under `late_absorb.late_rewrite`. Recent speech
of a stretch that is still being spoken keeps its live tail open, as before. Live speech cannot reach a locked card
anyway: a card locks only after a silence at least as long as the join's pause limit.

## Recognizer loops and sparse script (`CONVERSATIONS_V3_JUNK_LOOP_GUARDS`)

- `pre_filter`: a clause of one or two words said 8 or more times in a row by speakers positively proved not the
  owner (`_positively_not_owner`, the #27687 rule) keeps one copy. This applies inside a segment and across
  consecutive segments that say nothing else. A segment whose speaker identity is unresolved keeps every copy: it
  may be the owner's real speech. Runs of 3 to 7 copies ("yeah. yeah. yeah.") are backchannel and stay. Clauses of
  three or more words keep the existing rule of 3. A clause in unspaced script (はい, 对) never collapses and
  always counts in full on Home: in Japanese and Chinese it is real backchannel.
- `visibility.hide_fragments`: a listed short card counts such a loop once against the 20-word fragment floor only
  where `pre_filter` collapses it: speakers positively proved not the owner (`_positively_not_owner`). A loop whose
  speaker is unresolved may be the owner and counts in full, so an unresolved "No." ×8 card is not discounted. The
  real "Takk." card (973da180: about 11 minutes, "Takk." ×40, identity unresolved) leaves Home through the existing
  hollow-envelope rule (at least 10 minutes, under 50 words), with its transcript intact. It also counts only its non-script words
  when it has no recognised or hand-labelled owner speech, carries a spaced-language label (never `multi` or
  none, so mixed-language and unlabelled speech keep every word), and has unspaced-script letters arriving slower than 1.5 a second (`pre_filter.ISLAND_MAX_RATE`) over the card.
  This covers the cards where speaker resolution abstained, which `pre_filter`'s islands leave in. The transcript
  keeps the text.

## Notes that describe speech the card lost (`CONVERSATIONS_V3_STALE_OVERVIEW_RESET`)

A rebuilt open card keeps its id when a re-plan shrinks or moves it. If its new span covers less than half of
`[started_at, summary_covers_through]`, `planner.build` does the following:

- drops the overview, sections, participants and gist;
- takes the outline title again;
- clears `summary_covers_through` and `v3_notes_written`.

The card then owes fresh notes, or shows the outline's own line when it is under the notes minimum. Locked,
ended, backfilled and user-curated cards (a user title, a star, photos) never reset. Log: `event=v3_stale_notes_reset`.

## Background the outline describes as a recording is media (`CONVERSATIONS_V3_MEDIA_FROM_OUTLINE_WORDS`)

A `background` chapter whose own outline title or line names a recording is passed to `visibility.project` as
`media`. Only played audio nobody discusses as a topic names one by itself (audio guide or tour, museum audio:
`planner._MEDIA_SOURCE`). Media a real talk also discusses (video, podcast, broadcast, documentary, music, film,
advertisement, voice-over, narration, narrator, announcer, sign-off, lyrics, and a train, station, platform, subway,
airport, flight, boarding or public-address announcement: `_MEDIA_TOPIC`) counts only beside a word that it is being
played (audible, playing, plays, played back, in the background, on TV, on the radio, on screen: `_MEDIA_HEARD`).
"Review", "clip", "segment" and "audio" are not cues: they also name what a talk is about. A title whose head noun is
a review, unboxing or hands-on video ("Foldable iPhone Review Video", `_MEDIA_GENRE_TITLE`) names one too. So "They
plan the product video", "Advertisement campaign brainstorm", "Discussing the train announcements", "Podcast review
meeting" and "Review video plan", real talks the outline mislabels as background, stay listed conversations under the
wearer-uncertain rule, while "Train announcement playing on the platform" is media. The card is hidden, kept, retrievable and out of
the life graph. Before this rule, the wearer-uncertain rule promoted such a chapter to a listed conversation. The
stored `outline_kind` stays as the outline said, and a card stored as such media stays media when a later pass
re-plans it under another title, but only while its stored title or overview still names a recording by the same
test, so a card an earlier word list made media is judged again. "Video call" is not media. The word list is English, so a non-English outline
line keeps its kind.

## No follow-ups on dictation (`CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION`)

David, 2026-12-14: "If I already told an agent something, it means we probably don't need a follow-up on it." A
`voice_work` card no longer receives the "Follow-ups mentioned" rule, and `followups_section.enforce` drops the
section. The voice-work task rule (H12) is unchanged.

## Rollback

Set the switch to `off` on the services that run the v3 builder and notes. Cards already joined or reset stay as
written. The next rebuild applies the old rule.
