# Goals HTTP unit

| Rule | Test |
| --- | --- |
| Released descriptions, goal metrics and source aliases decode to canonical fields. | `TestCreateDecodesReleasedAliases` |
| Both create routes trim the outcome and fall back to the trimmed title for blank values. | `TestCreateNormalizesOutcome` |
| Invalid command bodies cannot reach storage. | `TestDecodeRefusesInvalidCommands` |
| Calendar dates, history limits and generation headers are validated before routing. | `TestDateAndHeaderValidation` |
| The HTTP shell mounts 18 routes and scopes lookups to the authenticated owner. | `goalstore.TestGoalHTTPCompatibility` |
