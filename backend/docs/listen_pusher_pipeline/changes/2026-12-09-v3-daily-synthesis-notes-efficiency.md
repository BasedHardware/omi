# 2026-12-09 — Daily synthesis threads, sub-minimum side-call skip, voice-work tasks, and unattributed follow-ups

## What changed

1. **Daily synthesis threads (`backend/utils/conversations/v3/daily_synthesis.py`):**
   - Drops sub-minimum cards (`BELOW_MINIMUM_REASONS`) from daily synthesis selection unless carrying an action item.
   - Supplies rounded conversation durations (e.g. `44m`) per episode, raises `MAX_THREADS` to `10` (targeting `~8`), enforces subject-only merging and explicit recall for `>= 30m` sessions, `>= 3`-card clusters, and money/spend/pricing/contract/hiring items, and deduplicates conversation IDs across threads in code.
2. **Sub-minimum side-call skip (`backend/utils/conversations/minimum_derived.py`, `backend/utils/conversations/process_conversation.py`):**
   - Under `CONVERSATIONS_V3_QUALITY_GUARDS`, finished automatic v3 cards under `MIN_HOME_WORDS` (`150`, re-checked against current transcript so later WAL growth runs full derived fan-out) skip folder, goals, and memory LLM calls while preserving action-item extraction and manual-end behavior.
   - Automatic v3 cards with no owner-marked segment also skip the goals call.
3. **Voice-work action-item precision (`backend/utils/llm/conversation_notes_prompts.py`, `backend/utils/conversations/quality_levers.py`, `backend/utils/conversations/v3/models.py`):**
   - Adds narrow `VOICE_WORK_ACTION_ITEM_RULE` applied only to `kind == 'voice_work'` cards so requests addressed to an AI assistant/agent/tool are not saved as the speaker's own tasks; explicit self-commitments remain captured.
4. **Unattributed "Follow-ups mentioned" notes section (`backend/utils/conversations/followups_section.py`, `backend/utils/llm/conversation_processing.py`, `backend/config/llm_input_versions.py`):**
   - Adds an optional, strictly unattributed "Follow-ups mentioned" section (max 5 bullets, code-enforced removal of any second-person bullet, dropped on `media`/`background`/sub-minimum cards) with zero task rows, zero memories, and zero attribution-policy changes. Bumps notes prompt version to `notes-15`.

## Evidence & rollout

- **4-day Pipeline Lab replay (`2026-11-28`, `2026-12-06`, `2026-12-07`, `2026-12-08`, `arm3b-r2b-h02b-h06-h12-h19a`):**
  - `daily_summary_chars`: `-47%` to `-76%` (`1453→771`, `4759→2067`, `5552→2077`, `8979→2144`).
  - `llm_calls_total`: `-15%` to `-24%` (`127→108`, `250→191`, `372→294`, `287→221`).
  - `action_items_total` & `memories_added`: `0` regressions on any day; `r20261026_02_total_leaks`: `0` on all 4 days.
  - `21` shown cards carry `"Follow-ups mentioned"` (`2/5/10/4` across the 4 days), `0` hidden cards carry it.
- **Ship posture:** ON by default under existing switches (`CONVERSATIONS_DAILY_SYNTHESIS_V2`, `CONVERSATIONS_V3_QUALITY_GUARDS`); held in Draft pending David's morning review.
- **Rollback:** `git revert` this PR restores prior prompts and side-call fan-out with no schema or data migration impact (`notes-14` cached results remain reusable).
