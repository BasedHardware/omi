# An old card that first appears on Home is not announced (2026-12-26)

**Problem.** A finished card can be hidden from Home, for example because it is short or it is not clear who spoke. Its
notes are written, and nothing is announced while it is hidden. When its recording is built again and the card belongs
on Home, it was announced as a new conversation to the person's connected apps and webhook, even when the talk was weeks
old. The day limit of [v3-quiet-late](2026-12-25-v3-quiet-late.md) looked only at cards that were finished for the first
time.

**Change.** The same limit now also applies when a card is first shown. If its text has been ready for more than 24
hours, the card takes the quiet mark: it is on Home at once, and no app, webhook, push or task is sent.

| Case | Result |
|---|---|
| The text was ready 24 hours ago or less | announced, as before |
| New words arrived for an old talk (a phone uploaded late) | announced, as before |
| The text has been ready for more than 24 hours | shown, not announced |
| The card was announced before it was hidden | left as it is |

**Why 24 hours, counted from the text.** It is the limit all other late cards have. An ordinary card is finished within
minutes of its text, so a day means that the server was late, not the person's phone.

**Way back.** Revert. Cards marked meanwhile keep the mark and stay on Home.

Code: `utils/conversations/v3/quiet_late.py`. Tests: `tests/unit/test_conversations_v3_quiet_late.py`.
