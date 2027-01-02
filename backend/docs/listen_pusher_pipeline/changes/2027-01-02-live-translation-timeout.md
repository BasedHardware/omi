Production Listen allows ten seconds for a viewed translation batch. The previous
three-second timeout could discard large structured responses while the gateway
continued generating them. This changes neither the number of attempts nor the
character budgets. Detail reads retain their separate three-second limit.

Release should compare Luna API errors and gateway latency on the translation
dashboard with worker occupancy after rollout. Restore the Listen deadline to
three seconds if contention or stale results increase. The live demand gate
continues to control admission. See [on-demand translation](../../translation-on-demand.md).
