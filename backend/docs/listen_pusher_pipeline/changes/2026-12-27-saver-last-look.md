# A playback save looks for deletions once more after it is recorded

A save of permanent [playback audio](../audio-custody-and-playback.md#playback-saver-claims) compared the deleted cards
of its conversation right before `workerd` recorded the pieces. It now compares them once more right after that, and a
second pass in the same save cuts out what was deleted in between. The rest of the sound stays stored the whole time.

- **It survives a crash.** `workerd` writes that the session owes a save in the same transaction as the first recorded
  piece. Only a save that finished its last look clears that.
- **Saved pieces with deleted time are looked at again** by the next save, before anything else and also when its time is
  up. So are pieces whose staged copy was missing: a save that died can have stored them before. Pieces without deleted
  time are not read again.
- **Audio that nobody recorded is erased later.** Each object of new sound carries the id of its save and its piece. The
  erasure job that a save writes before its first upload keeps the session too, and asks `workerd` which pieces were
  recorded. What nobody recorded, and no save can record any more, goes. A piece that is still the session's own keeps
  its sound. The job asks once a day for 30 days at most. While it gets no answer it asks every hour, and longer than
  that. A legal hold, or one that cannot be read, stops it and the job stays.
- **Two saves can share an object.** A save that finds sound of a piece stored by an earlier one writes that down in the
  earlier one's job before it records the piece, and before it erases what that sound replaces. The job then asks about
  that piece too. Before it erases an object the job writes that down in the same place, and no save can record anything
  with it from then on. It asks once more after that, for a save that came in between, and leaves what a save had noted to
  its next run an hour later: the record can be on its way. If that object was recorded after all, saves can use it again.
  A save that may not record what it wrote erases only what no other save has recorded or needs, also when both need it for
  the same piece.
- **A piece without words left goes also without its staged copy.** The marks on an object now say whose sound it is. One
  of another piece without words goes too. One that holds words of another piece stays, and so does one from before the
  marks.
- **A recording with an upload that its owner asked to delete is not saved at all**, whichever part of it carries the
  request, also when the request came to nothing. This is asked when a save is handed out and again when its pieces are
  recorded. The second question is asked under the lock of the owner's own privacy changes.

`workerd` hands out no save until it has a reader of those requests (`Store.DeletionRequests`). This change brings the
question and not a reader, so no save is claimed, offered or listed with it.

Roll out `workerd` first: an older one refuses the new field `saved` and cannot say what is recorded, and the save or the
erasure job is then tried again later. Rolling back needs nothing else.
