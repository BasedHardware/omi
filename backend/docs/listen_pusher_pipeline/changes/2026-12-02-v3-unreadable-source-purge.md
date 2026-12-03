# V3 audio purge after an unreadable source exhausts retries

A user can delete the last card claiming a recording while the recording is still pending.
For a completed recording with deleted spans and no surviving claims, the final builder
retry now commits the audio purge marker together with the unreadable disposition and
pending clear. The existing audio purge worker can claim that deletion after the commit.
Earlier retry attempts retain the pending marker so the builder can recover the source.
