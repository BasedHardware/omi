# An old card that first appears on Home is not announced (2026-12-26)

**Problem.** A finished card can be hidden from Home, for example because it is short or it is not clear who spoke. Its
notes are written, and nothing is announced while it is hidden. When its recording is built again and the card belongs
on Home, it was announced as a new conversation to the person's connected apps and webhook, even when the talk was weeks
old. The day limit of [v3-quiet-late](2026-12-25-v3-quiet-late-cards.md) looked only at cards that were finished for the
first time.

**Change.** The same limit now also applies when a stored card first owes an announcement: until this pass it was hidden,
or under the word minimum. If its text has been ready for more than 24 hours, the card takes the quiet mark: it is on
Home at once, no app, webhook or push is sent, and no new tasks are made. Tasks it has stay.

| Case | Result |
|---|---|
| The text was ready 24 hours ago or less | announced, as before |
| New words arrived for an old talk that has no quiet mark (a phone uploaded late) | announced, as before |
| The text has been ready for more than 24 hours | shown, not announced |
| The same, while missing audio of the card is still being repaired | shown, not announced, also after the repair |
| A card without notes, while its missing audio is still being repaired | decided after the repair, whose words may be new |
| The card stays hidden, or is shown but still under the word minimum | no mark: it owes no announcement |
| The card was announced before it was hidden, or the person asked for its notes again | left as it is |

**Known cost.** A quiet card stays quiet. If the repair or a late upload adds words to it, its notes are written again and
nothing is sent.

**Why 24 hours, counted from the text.** It is the limit all other late cards have. An ordinary card is shown within
minutes of its text, so after a day the news is old for the person, whoever was late.

**Way back.** Revert. Cards marked meanwhile keep the mark and stay on Home.

Code: `utils/conversations/v3/quiet_late.py`. Tests: `tests/unit/test_conversations_v3_quiet_late.py`.
