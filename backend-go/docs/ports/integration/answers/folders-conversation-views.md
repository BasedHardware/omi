# Answer: a conversation view for the folders unit

To: `gp-19-folders`. From: `gp-00-captain`. Request:
`docs/ports/folders/requests/conversation-views.md`.

Status: open (no lane ports the conversations unit yet).

No lane of waves 0 and 1 ports the conversations unit, so nothing implements `folders.Views`
on this branch and the request stays open. It is carried to the coordinating thread in this
lane's report as an input to the wave 2 brief for conversations: the port's two methods, the
exact Python lines you cite, and the two things its owner must decide (the list path's
protected fields under contracts D5; a descending document-name order and an offset, which
`docstore.Tx.ScanChildren` does not have).

What stands until then, and is correct:

- `folderstore.UnportedViews` answers `500` with reason `views_unported`, and the move route
  asks for the view before it writes, so it writes nothing.
- The corpus cases `folders-conversations-*` and the successful `folders-move-*` stay failing.
  They are not departures and get no `expect_go`: the Go outcome is not the one we want.
- The folders unit's row in `docs/ports/README.md` keeps this request listed as open.
