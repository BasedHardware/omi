# Main screens in their real states

Every scenario in `integration_test/visual_audit/` was drawn in six ways: dark, light, right to left, a
320×568 phone, the largest text size (3.1×), and both of the last two. To draw them again, see "Visual audit" in
`e2e/SKILL.md`. Pictures here show the app before the fixes.

| Area | States drawn |
|---|---|
| Home | empty, loading, failed, offline, 1 and 5,000 rows, long text; free with minutes used up, trial, paid; no pendant, pendant low |
| Conversation | empty, notes being written, notes failed, offline, long text, thousands of lines |
| Recording view | no words yet, long text, no audio, transcription down, reconnecting |
| Tasks | empty, loading, failed, offline, sign-in expired, 1 and 5,000 tasks, long text |
| Memories | empty, loading, failed, long text, 5,000 memories, locked |
| Chat | first use, history failed, offline, reply failed, long text, long draft |
| Search | browse, loading, nothing found, failed, partly failed |
| Device | none, away, paused, battery low, charging, long name, uploads stuck |
| Plan & Usage | free, free with minutes used up, paid, ending; plans loaded and failed |
| Onboarding, Settings | each step or page; blocked permission, long name and email |

## Decisions for the product owner

Nothing here was changed: each needs a choice about wording, layout or flow.

| What a person sees | Suggestion | Before |
|---|---|---|
| **Tasks, sign-in expired.** "Something went wrong! Please try again later." with no button, and a second, separate error above it. Trying later cannot help. | Say the sign-in expired, offer Sign In, and show one error, not two. | <img src="../../.agent-artifacts/ui-evidence/screen-states/010-mobile-ios-ask-tasks-signed-out.png" width="130"> |
| **Chat history failed to load.** The ordinary greeting, as if there had never been a chat. | "Couldn't load your chat" with Try Again above the greeting. | <img src="../../.agent-artifacts/ui-evidence/screen-states/011-mobile-ios-ask-chat-history-failed.png" width="130"> |
| **Home and Tasks offline.** The same "Something went wrong!" as a server failure. | Use the offline words Chat already has. | <img src="../../.agent-artifacts/ui-evidence/screen-states/012-mobile-ios-ask-home-offline.png" width="130"> |
| **A plan that ends in days.** Plan & Usage looks the same as a plan that renews. "1,000 of 1500 min" also mixes number formats. | Show "Ends on <date>" under the plan name; group both numbers. | <img src="../../.agent-artifacts/ui-evidence/screen-states/013-mobile-ios-ask-plan-ending.png" width="130"> |
| **Delete Account, status not loaded** (is a deletion already waiting?). A lone "Try Again" that never says what failed. The Delete button stays off. | Add the failure in words above the button. | <img src="../../.agent-artifacts/ui-evidence/screen-states/014-mobile-ios-ask-delete-account.png" width="130"> |
| **Pairing at the largest text size.** The buttons fill the page; the steps are above them and must be scrolled to. | Let the buttons scroll with the steps at large text. | <img src="../../.agent-artifacts/ui-evidence/screen-states/015-mobile-ios-ask-pairing-steps.png" width="130"> |
| **Live transcript.** Names and times grow with the text size, the spoken words do not. | Let the words follow the text size too. | <img src="../../.agent-artifacts/ui-evidence/screen-states/016-mobile-ios-ask-live-text-size.png" width="130"> |
| **Home titles at the largest text size.** One line leaves one word. | Two lines from 1.6× up. | <img src="../../.agent-artifacts/ui-evidence/screen-states/017-mobile-ios-ask-home-titles.png" width="130"> |
| **Long conversation title.** Cut at three lines with no way to read the rest except Rename. | Show it whole on tap. | <img src="../../.agent-artifacts/ui-evidence/screen-states/018-mobile-ios-ask-long-title.png" width="130"> |
| **Overdue tasks** come after Later. | Put Overdue first. | <img src="../../.agent-artifacts/ui-evidence/screen-states/019-mobile-ios-ask-tasks-order.png" width="130"> |
| **Green and orange words in light mode** ("Completed", "Connected", "This is turned off in Settings") have a contrast near 2:1; 4.5:1 is readable. | Colour the icon or dot, keep the words in the text colour. | <img src="../../.agent-artifacts/ui-evidence/screen-states/020-mobile-ios-ask-green-text.png" width="130"> |

Smaller, without a picture: a failed Dream Report shows "HTTPStatusError"; "Device Diagnostics" is
shortened on a small phone; the dots between the figures under the pendant are left at the end of a line when they wrap.

## Fixed, worst first

| What a person saw | When | Before |
|---|---|---|
| The reason and Try Again of a failed chat reply were off the screen or one letter wide. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/001-mobile-ios-chat-reply-failed.png" width="130"> |
| A long chat draft pushed Send off the screen. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/002-mobile-ios-chat-long-draft.png" width="130"> |
| "Summary failed" sat behind Ask Omi and the page did not scroll to Try Again. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/003-mobile-ios-conversation-summary-failed.png" width="130"> |
| Search failure: Try Again was cut off. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/004-mobile-ios-search-failed.png" width="130"> |
| The Tasks error was white on white, and its loading rows were dark. | Light mode | <img src="../../.agent-artifacts/ui-evidence/screen-states/005-mobile-ios-tasks-failed-light.png" width="130"> |
| All four usage figures were cut in half. | Small phone, ordinary text | <img src="../../.agent-artifacts/ui-evidence/screen-states/006-mobile-ios-usage-tiles.png" width="130"> |
| A message with a button was one letter wide and covered the page. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/007-mobile-ios-update-toast.png" width="130"> |
| Integration names were one letter wide. | Largest text | <img src="../../.agent-artifacts/ui-evidence/screen-states/008-mobile-ios-integrations.png" width="130"> |
| Row titles broke inside a word. | Small phone, ordinary text | <img src="../../.agent-artifacts/ui-evidence/screen-states/009-mobile-ios-settings-word-breaks.png" width="130"> |
