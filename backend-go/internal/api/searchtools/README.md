# Search overview

TestOverviewAdmission checks the read policy. TestSearchOverview in cmd/apidreplay
compares responses and state against port_goldens unit searchtools in
cmd/apidreplay/testdata/searchtools. No app, calendar or retrieval tools are registered here.

Counts run sequentially under one request budget. Python schedules them together,
so a slow query can leave more later counts null here. Check latency with large
folder sets before rollout. The shared conversation count also checks
home_hidden_reason. Keep that query in the cost estimate for each folder and starred.

For N folders budget N + 6 snapshot marker reads and N + 1 additional
home_hidden_reason streams. Compare database/conversation_visibility_counts.py:233
with internal/adapters/conversationviews/count.go:154. Check timeouts against
routers/search.py:89-112 and internal/adapters/searchtoolsstore/overview.go:129.
For malformed folder fields Python uses str (routers/search.py:115) and Go
uses fmt.Sprint (overview.go:30). Leave the unit outside production while
these differences are under review.
