# Screen frames API

| Rule | Test |
| --- | --- |
| Mount the 17 direct routes with a single public screenshot audience. | `TestUnitMountsDirectRoutes` |
| Bound, re-encode and strip metadata from accepted upload images. | `TestCanonicalImageVerifiesAndBoundsDecoding` |
| Store UTC milliseconds and apply same-day bounds. | `TestTimestampNormalizationUsesUTCAndFloorsMilliseconds` |
| A summary lookahead is a truncation signal. Device coverage describes observed data. | `TestSummaryLookaheadAndUnknownDeviceCoverage` |
| Sync accepts Python field names and gives explicit desktop aliases precedence. | `TestSyncRowPythonAliases` |
