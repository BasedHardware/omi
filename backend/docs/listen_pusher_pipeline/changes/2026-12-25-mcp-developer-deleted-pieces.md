# MCP and the Developer API follow the conversation page

The MCP tools, their REST routes and the Developer API use the
[visibility rule](../audio-custody-and-playback.md) of the conversation page for its owner. A card with a cut keeps its
place, times and remaining words, with a blank title and overview.

- `visible_cards(..., owner=True)` in `utils/conversations/media_disclosure.py` serves them. A list row read without its
  lines comes back as stored unless a deletion touches it. A line can run past the end of its card, so the lines are
  read for each card whose recording lost a piece, and only for those.
- An account that never deleted anything pays one marker query for a page of list rows.
- The MCP field masks carry the fields the rule needs. No response returns them.
- If a source or a marker cannot be read, a tool answers `unavailable` and a route answers 503.
- A card list replaces hidden rows with older ones, using at most five reads for one page.

No flag or data rewrite. See `tests/unit/test_mcp_developer_deleted_pieces.py`.
