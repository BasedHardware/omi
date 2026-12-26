# Less junk on Home

Owner feedback for December 7 to 13 found eleven minutes of "Takk." on a card, a cough between Japanese fragments
listed on Home, short cards carrying a summary of a different talk, and agent instructions repeated as "Follow-ups
mentioned". Three deterministic rules in the
[conversations v3](../conversations-v3.md) builder address them. Each rule is on by default and has its own kill
switch. Every rule is read on each pass, so an env change takes effect on the next pass. None of them adds a model
call or changes the outline prompt.

## Recognizer loops and sparse script (`CONVERSATIONS_V3_JUNK_LOOP_GUARDS`)

- `pre_filter`: a clause of one or two words said 8 or more times in a row by speakers positively proved not the
  owner (`positively_not_owner`, the #27687 rule) keeps one copy. This applies inside a segment and across
  consecutive segments that say nothing else. A segment whose speaker identity is unresolved keeps every copy: it
  may be the owner's real speech. Runs of 3 to 7 copies ("yeah. yeah. yeah.") are backchannel and stay. Clauses of
  three or more words keep the existing rule of 3. A clause in unspaced script (はい, 对) never collapses and
  always counts in full on Home: in Japanese and Chinese it is real backchannel.
- `visibility.hide_fragments`: a listed short card counts such a loop once against the 20-word fragment floor only
  where `pre_filter` collapses it: speakers positively proved not the owner (`positively_not_owner`). A loop whose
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

## No follow-ups on dictation (`CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION`)

David, 2026-12-14: "If I already told an agent something, it means we probably don't need a follow-up on it." A
`voice_work` card no longer receives the "Follow-ups mentioned" rule, and `followups_section.enforce` drops the
section. The voice-work task rule (H12) is unchanged.

## Rollback

Set the switch to `off` on the services that run the v3 builder and notes. Cards already collapsed or reset stay as
written. The next rebuild applies the old rule.
