# Measure queued outline recovery deliveries

An explicit detail open that queues outline recovery already counts its enqueue attempt as
`omi_conversations_v3_wakes_total{source="outline_open"}`. Its reconcile deliveries now count as
`omi_conversations_v3_deliveries_total{name_class="outline_open"}`. The validated request stage supplies
the delivery class, so queued tasks keep their existing names and same-minute deduplication. Ordinary
builder continuations still use the task-name shape for their delivery class.

See the [recording-derived conversations contract](../conversations-v3.md#recording-derived-conversations-v3).
