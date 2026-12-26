# Fast Finish yields to batch on a Soniox spend refusal

A local spend refusal after file upload stops the provisional pass before the paid
transcription request. Fast Finish reports `admission_refused` and leaves the
recording to batch. Later chunks cannot switch to a paid fallback. An HTTP 429
still follows the vendor failure policy.

The [admission rollout](../../vendor-admission.md) stays disabled. This change
adds no flags. The synchronous HTTP contract and chunked Fast Finish tests cover
the refusal and the vendor response separately.

The spend stop reaches concurrent chunks before Soniox file cleanup starts.
With admission active, each paid Modulate language probe also requires a
separate ticket for its measured duration. A denied probe stays unavailable
without a vendor request or error burn.
