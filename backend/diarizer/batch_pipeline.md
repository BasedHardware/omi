# GPU chain integration and qualification

This is an unconnected worker implementation for PR #21674. Existing sync and
batch HTTP services do not import it, so default-off routing remains unchanged.
The [scheduler contract](../docs/batch-pipeline-worker.md) owns admission, leases,
heartbeats, retries and ordered merge. Each input is a conversation/capture span,
target at most one hour, hard ceiling 7200 seconds. Internal ASR windows are not
queue units and do not change the durable merge key.

Run one process and construct models once per GPU. Compose `create_local_worker`
with explicit VAD, Parakeet and community-1 models plus fetch/decrypt and durable
persist/encrypt callbacks. Invoke `process_batch` from a blocking GPU worker lane;
never the async API event loop. Its process-wide lock serializes the entire
chain. No extra model thread, HTTP service or vendor call is created. Runtime
image/dependency co-residency, memory budget and model startup remain unqualified;
neither existing diarizer nor Parakeet image is changed by this implementation.

Canonical staged input is mono PCM16 WAV at 16kHz. Decode once into float32 and
run VAD on that waveform. VAD silence persists a silence result without either
ASR or diarization. The host decoded working set is bounded to two audio-hours;
GPU ASR windows sort across owners by duration and pack against padded seconds
and model batch size. Windows pad VAD edges and retain context across forced
cuts. Midpoint ownership restores conversation clocks and discards duplicate
context words. Overlapping voices and model substitutions still require public
reference scoring; token counts alone cannot establish word quality.

The words provider defaults to Parakeet and diarizer to pyannote. Registries admit
future alternatives only when explicitly supplied; unknown selections fail
closed. Single-speaker skipping requires the existing calibrated resolution's
>=90% coverage and exactly one identity. No heuristic based on words or VAD
segment count may claim a single speaker. Diarization is per conversation;
speaker labels never pool across owners. Payloads retain words and turns as
separate evidence for the downstream projection/assignment layer; this worker
does not name speakers or write user conversation records.

Capture units are cut at upload boundaries, so a unit whose VAD speech starts at
sample 0 usually starts mid-utterance, and Parakeet TDT v3 then decodes nothing
(decoder start-state blank; KB `projects/parakeet-primary/evidence/2026-09-21-tdt-empty-output-root-cause.md`).
Normal ASR windows use only their own unit. The empty-ASR safety net can still
read the bounded predecessor cache for a retry. The local worker runs serial
pyannote segmentation and diarization.

**Serial VAD segmentation reuse** (`BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED`,
chart `vadSegmentationReuseEnabled`, **default on**; `false` is the kill
switch). A unit diarized at full length (speech-only
off, dense units kept over 80%, no evidence) used to run the segmentation model
twice: once in VAD, once in `get_segmentations`. `VadSegmentationReuse` keeps
the raw multilabel scores the VAD inference passes to its
`pre_aggregation_hook` and hands them to the diarizer for that same waveform
array (identity, held weakly). It installs only when `unsupported_reason`
proves the two inferences share the model, chunking and forward batch, so the
scores are the ones the second forward would produce; the result does not
change. Compacted waveforms, other units and shape mismatches run pyannote's
own segmentation. Scores of VAD-silent units are dropped at once; the rest live
no longer than the decoded waveform (about 11% of its bytes).

**Kernel fast path** (`BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED`, chart
`kernelFastpathEnabled`, **default on**; `false` is the kill switch, SCA-5987).
Three changes from the dev-L4 Bench A replay (omi-knowledge-base
`projects/compute-cost/evidence/2026-12-17-dev-l4-kernel-and-mps-bench.md`):
244/244 identical words and speaker counts, WER and DER unchanged.

- *TDT graph reservation.* `reserve_tdt_graph` sizes NeMo's label-looping CUDA
  graph state to at least the model batch (8) by 900 projected steps on its
  first capture. Stock NeMo recaptured every time a call brought more windows or
  longer audio (19 times after warmup on the replay); now it captures once.
  Real lengths and dynamic encoder shapes are unchanged. A longer call (a padded
  retry past 72 s) grows the graph exactly as before and counts
  `omi_batch_asr_tdt_graph_captures_total{shape="grown"}`. Captures only run
  with CUDA-graph decoding on; phrase boosting reserves its multi-model first.
- *WeSpeaker-only TF32.* The serial shared trunk runs `forward_frames` and
  `forward_embedding` with TF32 matmul and cuDNN enabled and restores both
  flags after each forward. Segmentation, ASR and the per-pair fallback stay
  FP32. Pyannote-wide TF32 (segmentation cosine 0.8977) and global TF32 (33
  changed transcripts) were falsified and must not be enabled.
- *Two-anchor single-speaker bypass.* A unit with more than two active chunks
  and at most one active local speaker per chunk embeds only its first and last
  active chunk. At cosine >= 0.85 it gets one cluster (VBx's own one-cluster
  return), and pyannote keeps the segmented activity, so turns follow
  segmentation exactly. Below the threshold the unit embeds every chunk and
  clusters as before. Placeholder vectors never reach VBx.
  `omi_batch_diarize_single_speaker_anchor_total{outcome}` counts both.

Not built, falsified on the same replay: static encoder padding,
`torch.compile`/reduce-overhead, off-lock VBx, batched recovery credit. The
replay's direct ASR call and single host transfer were left out: together they
added under 2% and would bypass NeMo's `transcribe` contract.

Pre-STT live reuse additionally defaults off. It requires existing lineage gates
plus an injected resolver's immutable-audio-bound full-source-coverage and
words-of-record-quality receipt. Current lexical dedupe runs after STT and cannot
issue that receipt. With no eligible receipt ASR runs normally. Missing or
ambiguous proof never causes audio loss. Aggregate worker counters have no owner
labels and are cumulative per instance.

Per-item decode/VAD/diarization/persistence failures return no result for that
item; scheduler retries those leases. A model-call failure invalidates that
microbatch's participating items. A durable result URI is returned only after
persistence succeeds. Heartbeat must run independently while this synchronous
chain holds a GPU; request completion is not a durability boundary.

Qualification command, from `backend/` on an isolated dev GPU, using public AMI
PCM and its aligned public transcript:

```bash
PYTHONPATH=. python diarizer/batch_pipeline_benchmark.py \
  --audio /public/ami.wav --reference /public/ami-reference.txt \
  --output /receipts/ami-asr-ablation.json
```

Optional `--vad-json /public/vad-spans.json` selects the same VAD spans in all
window cells; the whole baseline retains full audio. Compare that run to a run
without VAD to isolate VAD boundary effects. This measures ASR only, not full-chain
throughput. Batch size is the maximum window count, and effective sizes are
reported. Whole-input full attention is excluded above 300 seconds to avoid an
unbounded quadratic allocation. The [October 15 isolated dev L4 receipt](batch_pipeline_benchmark.md)
measures ASR batching and a length-dependent word-loss mitigation. The exact
reported 17% vendor-relative deficit was not reproduced. VAD compaction failed
its word-quality gate and remains off. Co-resident model memory, pyannote DER,
failure recovery and full-chain latency still require runtime qualification.

## Pool boundaries and stored-audio compaction

`BATCH_PIPELINE_POOL_KIND=dedicated_batch` is the default. Set
`BATCH_PIPELINE_UNIT_SECONDS` per pool (dedicated default/hard cap 7200 seconds).

`shared_live` is retired: the scheduler no longer leases work onto a live GPU,
and the worker rejects any pool kind other than `dedicated_batch`. Hour-sized
conversation compute must never run on live Parakeet pods. A running inference
cannot be preempted: the October 15 dev requalification's 3600-second backfill
rejected every overlapping live upload and used 10.76 GiB.

The stored-audio path stays on original audio: shadow ASR transcribes each
bounded audio window and the shared pyannote final-pass seam diarizes the
complete original PCM, so word, turn, overlap and embedding clocks stay on the
original timeline. The optional local VAD compaction wrapper
(`TRANSCRIPTION_FINAL_PASS_VAD_COMPACTION_ENABLED`) served off on every surface
and was retired 2026-11-22.

The sync adapter already receives words; it makes no additional Parakeet call.
No Nemotron routing or cascade is introduced. The selector remains
available; pyannote stays the default.

Pre-STT WAL coverage now emits `reason` in its existing aggregate log and
`omi_sync_wal_audio_coverage_total{outcome,reason}`. Reason values are bounded to
none/unparseable/degraded/truncated/overflow/evidence/geometry/error/other.
Matcher/proof eligibility is unchanged. This distinguishes missing evidence,
geometry failures and degraded/truncated lookups without exposing user data.
