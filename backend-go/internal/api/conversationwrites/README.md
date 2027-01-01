# Conversation edits

PATCH title, starred, visibility, summary and events. Locked rows enter the
recovery port only after the edit transaction has returned, and a successful
heal starts a fresh edit transaction. Route wiring requires the recovery
adapter. Title and starred also require a committed-row renderer. Indexed
edits require Dream and a serving search convergence consumer.
