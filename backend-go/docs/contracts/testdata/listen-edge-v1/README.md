# LEP1 golden vectors

Normative test data for [`../../listen-edge-v1.md`](../../listen-edge-v1.md). Plain JSON, one
case per file, so any language can load them. Never edit a vector: a change is a new version.

`audio_batch/valid_*.json`: `hex` is the exact message; `batch` is what it decodes to.

```
{"description": str, "hex": str,
 "batch": {"kind": "audio" | "tiny" | "decode_failed", "flush_reason_gap": bool,
           "seq": int, "rate": int,
           "frames": [{"recv_unix_ns": int, "raw_hex": str, "claim": str, "pcm_hex": str}],
           "vad": null | {"first_window_sample": int, "probs": [float]}}}
```

`claim` is the claim's UTF-8 text ("" for none). Probabilities are exact in binary32.
`recv_unix_ns` and `first_window_sample` are integers wider than 2^53: read them as integers.

`audio_batch/invalid_*.json`: `{"description", "hex", "error"}`, where `error` is the first
failure in the contract's validation order.

`edge_control/*.json`: `{"description", "text", "result": "control" | "forward" | "error"}`,
with `control` (`coalesce_ms`, `vad`, `vad_from_sample` or null) for `control` and `error` for
`error`.

`cohort/bucket.json`: `bucket(uid, "listend_edge_v1")` for a few uids, with the float's bits.
