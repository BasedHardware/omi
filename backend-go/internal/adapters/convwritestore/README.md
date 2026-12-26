# Live windows

TestMarkerRefresh checks the hourly refresh against Redis. TestLivePolls in cmd/apidreplay
covers the owner projection, two disjoint query bands, hidden windows and holdout.
Each band streams the remaining allowance of the 200-row cap in one snapshot instead of
paging every 50 rows. No transcript is selected. Redis client markers are best effort.
