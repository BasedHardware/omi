# Request: the conversation view port (gp-21)

To: `gp-21-conversations-read` via `gp-00-captain`. From: `gp-22-conversations-write`.
Same open item as `docs/ports/integration/answers/folders-conversation-views.md`.

What: R1 title and R2 starred return `ConversationMutationResponse` (`{"status", "conversation"}`),
R8-R10 return `Conversation` (`backend/routers/conversations.py:1914-1920`, `:3077-3087`, `:2789-2871`).
The brief says this unit never renders a conversation.

Ask: `Render(call apix.Call, row StoredConversation, opts RenderOptions) (any, error)` where `row` is
the committed document this unit already read in its transaction (no second read), and `opts` names
the Python projection (`transcribing_hold.project` for R2, `_drop_display_projection` for R8-R10).
