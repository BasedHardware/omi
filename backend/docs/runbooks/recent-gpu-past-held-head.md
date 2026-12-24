# Recent GPU work behind provider history

Keep recent_gpu_past_held_head off until approved. This Python merge experiment targets explicitly selected owners with a held provider result captured more than 24 hours ago. Do not enable gpu_past_held_head or change the provider release gate. If both rules select an owner the narrower one wins.

Measure recent_gpu_past_held_head commits, backlog depth and projection lag against untreated owners. Stop on a sibling order violation, duplicate accounting, privacy refusal bypass, unexpected historical release or increased error rates. Remove the selection to stop new bypasses. Review by 2027-01-07.

The read cursor seeks to the last 24 hours on one existing 160-row ready page and one transactional pending page. A fresh foreground result, ambiguous binding, target shared with the current head, partial recording or unsettled predecessor blocks the bypass. Targets assigned later still require normal projection checks. Earlier siblings are checked across the cutoff. The same immutable segment and accounting keys go through ordinary projection. The old head remains pending and can append as a late capture only through a separately authorized release.
