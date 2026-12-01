# Batch final-pass speaker provenance

The batch final pass stamps `final_centroid` on segments where its centroid
evaluation establishes a voice identity or an explicit non-match. The
conversation resolver continues to stamp `conversation_voice`. Owner
attribution accepts `final_centroid` when the segment qualifies as a confident
owner label. Manual label precedence still applies. Insufficient evidence
preserves the prior identity, status, and provenance.

Rollout follows the existing `BATCH_FINAL_PASS_ENABLED` gate. The batch
final-pass unit cases exercise provisional live labels with confirmed owner and
contact matches, explicit non-matches, and insufficient evidence. Owner memory
admission tests cover both trusted provenance values.

After the batch final pass serves traffic, verify settled source counts and
confirm that segments without sufficient evidence keep their prior decisions.
