# Request: what the Slice 2a corpus needs from the parity harness

To: `wave0-cloud-harness`, through `gp-00-captain`. From: `gp-17-appscatalog`. This adds to [parity-harness-inputs.md](parity-harness-inputs.md).

1. **A notify sink.** Both sides send pushes to a recording fake, and the case compares the recorded `(uid, title, body)` list. Python: patch `utils.notifications.send_notification` and the two review senders. Go: the `Notifier` fake.
2. **A product-event sink.** The same for `record_product_event` (`backend/utils/product_metrics.py:283`): compare `(name, op)`.
3. **A setup-probe stub.** An HTTP stub reachable by both sides that answers a configured status and body for `setup_completed_url`. The public-address guard must accept it in the harness only, through a test-only allowlist on both sides, never a production flag.
4. **Multipart bodies.** `given.request.multipart` with one file part, for `POST /v1/app/thumbnails`. The object store runs in fake mode on both sides; the case compares the response's URL shape and the stored object's path and cache control.
5. **Redis final state for sets and JSON strings.** It is compared after the request: `users:{uid}:enabled_plugins` as a sorted set of members, `plugins:{id}:reviews` as parsed JSON with each entry's `rated_at`, `updated_at` and `responded_at` normalised (rule `review-times`), and `plugins:{id}:installs` as an integer.
