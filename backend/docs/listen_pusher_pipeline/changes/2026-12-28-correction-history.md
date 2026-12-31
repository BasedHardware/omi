# Clear correction history when a conversation is deleted

An owner cascade clears Review history attributed to the conversation under the account's memory deletion gate.
Conversation-only deletes and merges keep their scope. A hold defers the cascade.

History follows the conversation that holds it now. History with more than one owner stays. The request does a
bounded part and the accepted erasure job continues from the last complete page. A page that changed is read again.

See the [scope and job cases](../../../tests/integration/test_review_history_jobs.py) and
[recovery cases](../../../tests/integration/test_review_history_recovery.py).
