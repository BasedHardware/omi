# Main screens in their real states

Every scenario in `integration_test/visual_audit/` was drawn in six ways: dark, light, right to left, a
320×568 phone, the largest text size (3.1×), and both of the last two. To draw them again, see "Visual audit" in
`e2e/SKILL.md`.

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
