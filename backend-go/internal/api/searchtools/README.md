# Search overview

TestOverviewAdmission checks the read policy. TestSearchOverview in cmd/apidreplay
compares responses and state against port_goldens unit searchtools in
cmd/apidreplay/testdata/searchtools. No app, calendar or retrieval tools are registered here.

Counts run sequentially under one request budget. Python schedules them together,
so a slow query can leave more later counts null here. Check latency with large
folder sets before rollout. The shared conversation count also checks
home_hidden_reason. Keep that query in the cost estimate for each folder and starred.
