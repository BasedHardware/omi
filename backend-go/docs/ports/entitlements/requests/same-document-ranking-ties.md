# Decide the order of equal-ranked features within a document

The two Round 10 draft cases `ent-llm-five` and `ent-llm-three` seed six equally ranked features in one Firestore document. Python preserves the decoded Firestore map order on equal totals. Go orders features lexically within the same document. Both preserve first-seen order across documents.

| Route | Python | Go |
| --- | --- | --- |
| `GET /v1/users/me/llm-usage?days=1` | `late_feature,f,d,e,a` | `late_feature,a,b,c,d` |
| `GET /v1/users/me/llm-usage/top-features?days=1` | `late_feature,f,d` | `late_feature,a,b` |

The initial comparison at Round 10 reported only the feature names and order as differences for these cases. Eight additional Python recordings of the summary case returned the same ranking.

Accept lexical order for same-document ties. Record the two original fixture inputs as `entitlements-llm-five-same-document-ties` and `entitlements-llm-three-same-document-ties` from Round 10 `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. Pin each Go outcome in `expect_go` after measuring it. Keep the Python order in `then` and retain the comparisons for the response and read budget.
