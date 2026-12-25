# Count people with stalled V3 Home delivery

Upload acceptance can stay healthy while a blocked V3 builder stops new cards.
The hourly age census can now count distinct affected people and separate the
incident backlog from newer stalls. For people still receiving cards it separately reports
active set-aside recordings and their median pending age. A prior scrape cannot
supply a missing bucket for a newer observation. Sampling defaults on with the census. See the
[contract](../sync-and-recovery.md#v3-home-stall-census) and
[alert runbook](../../runbooks/v3-home-stalls.md). Synthetic checks live in
`tests/unit/test_v3_home_stalls.py`.
