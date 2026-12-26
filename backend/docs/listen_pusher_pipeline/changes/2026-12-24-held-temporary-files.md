# Keep chat voice messages and import archives under a legal hold

Both go to the temporary bucket with a `custom_time` one day ahead. The app then hid each voice message after 8 minutes
without checking the hold, and the bucket rule erased the hidden version about a day later. `hold place` runs once, so
files uploaded after it were not covered.

Now the upload checks the hold and protects the file, and the delete checks it again and erases one exact version. If
the hold cannot be read, the upload still succeeds, the file expires in seven days instead of one, and the delete is
retried up to five times, 8 minutes apart. If a hold ends while a file is being marked, the mark is taken off again.
`hold place` and `hold release` also cover import archives and hidden versions. A voice message whose name the client
chose is stored under a unique folder, because a held file cannot be replaced. No flag, no wire change, and no change
to the bucket rules.

Counter: `omi_temporary_files_total{reason}`. Contract: [the staging bucket and holds](../../runbooks/support-api-cloud-run.md#legal-holds-and-the-staging-bucket).
Covered by `tests/unit/test_temporary_file_holds.py`.
