# Upload status after cloud sync is switched off (2026-12-25)

When an owner switches cloud sync off, Go Batch erases transcripts it has not published yet
(`withholdSQL` in `backend-go/internal/adapters/sessionprivacy/withheld.go`). The upload's status then read
`completed`, because a finished chunk without a result was taken for silence. The app treats `completed` as
permission to delete its own copy of the audio, so those words were lost everywhere.

Such an upload now reads `failed`. Silence is still `completed`: it never has a `result_revision`, while
withheld text keeps the revision it was settled with. Text that had already reached a conversation is not
affected. The phone keeps its file and a new upload gets the usual 409 while sync is off.

Test: `TestUploadStatusAfterCloudSyncOff` in `backend-go/cmd/workerd`.
