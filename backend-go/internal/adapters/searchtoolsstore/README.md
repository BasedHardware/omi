# Search overview counts

TestAbsentAndBlankIcon covers the two icon defaults. TestSearchOverview in cmd/apidreplay
checks mixed visibility, recap overlap, active people, memory fallback and folder counts.
The conversation counts use the mounted count reader, including its quarantine exclusions.
Each tile reads its own fenced snapshot. Python's default 24 second budget applies here.
Counts run sequentially to keep the request capability inside the calling scope. On slow stores later tiles may therefore hit the deadline sooner than under Python concurrency.
