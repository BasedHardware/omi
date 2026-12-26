# MCP and the Developer API follow the conversation page

The MCP tools, their REST routes and the Developer API use the
[visibility rule](../audio-custody-and-playback.md) of the conversation page for its owner. A card with a cut keeps its
place, times and remaining words, with a blank title and overview.

- `visible_cards(..., owner=True)` verifies the recordings even for an account with no deletion markers.
  Each recording costs two reads, one for the row and one for its marker. Card and neighbor markers are checked
  in batches. Source checks and any reloads share the request's read budget across page refills.
- A list loads lines when a cut or a withheld source might reach a card. It checks the refreshed sources and
  uses the same document for metadata and lines. A plan lock cannot restore a hidden card. Locked multipart
  words are never loaded to resolve a cut. Such a card is omitted without interrupting the rest of a search.
- The Developer API rechecks nonempty conversation pages at the source and checks visibility before a PATCH
  and again before returning the result.
- The MCP field masks carry the fields the rule needs. No response returns them.
- If a source or a marker cannot be read, a tool answers `unavailable` and a route answers 503.
- A card list replaces hidden rows with older ones, using at most five reads for one page.

No flag or data rewrite. See `tests/unit/test_mcp_developer_deleted_pieces.py`.
