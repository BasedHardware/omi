# 2026-12-25: a silent repair keeps its mark on an automatically discarded recording

- An operator repair with `--silent` marks the conversation (`sync_silent_redrive_revision`), so that its new revision sends
  nothing. The mark was left out for every assignment without new text, although an automatically discarded recording gets a
  new revision there.
- It is now left out only when nothing was written to the conversation. Text and charges are the same.
