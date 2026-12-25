# Translate short lines that never got a full stop

Live translation puts off a foreign line that has no sentence end and fewer than 12 words, because more words may
follow. Nothing looked at that line again, so it stayed untranslated on the live screen.

The coordinator (`utils/translation_coordinator.py`) now sends lines still waiting when a segment from another speaker
arrives, and when the session flushes at its end. The language check is unchanged: a line that is not confidently
foreign is still left alone. No flag, setting, wire or payload change.
