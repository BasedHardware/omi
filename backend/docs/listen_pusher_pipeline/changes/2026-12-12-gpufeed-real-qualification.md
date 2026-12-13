# GPU feed dev qualification

## Round 2 — dynamic output parity failed

**Keep #28315 in draft.** Three workers reached 313.90 audio-h/L4-h raw,
17.7% above Python's 266.60, with 201/248 exact matches. Two workers
reached 260.97, 2.1% below Python, with 199/248 exact matches. Fixed
eight-unit groups restored 248/248 parity. The protocol preserves the
reference output when membership and order match. Dynamic grouping still
changes words and clocks, and one raw three-worker unit changed speaker turns.
With fixed groups, the three-worker diagnostic was 13.6% faster than raw Python.
That diagnostic bypasses the scheduler and cannot qualify its default behavior.

Measured 2026-12-13 04:37–04:58 UTC on the same dev pod. All arms passed
the zero-error and memory gates. Peak VRAM was 15,386 MiB (15.03 GiB),
below 21.5 GiB. Peak host memory was 19.50 GiB, below 26 GiB.

| Arm | Wall s | Audio-h/L4-h | GPU mean | VRAM peak MiB | Host peak GiB | Exact | Errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python 2 × depth 3, 3.2 s claim | 38.251 | 184.44 | 60.9% | 11,939 | 15.41 | 248/248 | 0 |
| Python 2 × depth 3, raw | 26.463 | 266.60 | 89.0% | 11,939 | 15.43 | 248/248 | 0 |
| Go 2, dynamic, raw | 27.033 | 260.97 | 85.2% | 11,087 | 14.30 | 199/248 | 0 |
| Go 3, dynamic, raw, 7G | 22.475 | 313.90 | 94.9% | 15,386 | 19.26 | 201/248 | 0 |
| Go 2, dynamic, 1.8 s prep | 28.176 | 250.39 | 78.5% | 11,087 | 14.06 | 205/248 | 0 |
| Go 3, dynamic, 1.8 s prep, 7G | 24.737 | 285.20 | 86.1% | 15,386 | 19.45 | 196/248 | 0 |
| Go 2, fixed groups, raw | 26.623 | 265.00 | 85.8% | 11,087 | 14.08 | 248/248 | 0 |
| Go 3, fixed groups, raw, 7G | 23.293 | 302.88 | 96.2% | 15,386 | 19.50 | 248/248 | 0 |

| Go arm | Full flights / all | Text changed | Clocks only | Word edits | WER | Turn changes | DER |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Go 2, dynamic, raw | 30/33 | 20 | 29 | 87 | 1.494% | 0 | 0.0000% |
| Go 3, dynamic, raw, 7G | 30/32 | 15 | 32 | 35 | 0.601% | 1 | 0.0013% |
| Go 2, dynamic, 1.8 s prep | 30/33 | 10 | 33 | 21 | 0.361% | 0 | 0.0000% |
| Go 3, dynamic, 1.8 s prep, 7G | 30/34 | 15 | 37 | 81 | 1.391% | 1 | 0.0013% |
| Go 2, fixed groups, raw | 31/31 | 0 | 0 | 0 | 0.000% | 0 | 0.0000% |
| Go 3, fixed groups, raw, 7G | 31/31 | 0 | 0 | 0 | 0.000% | 0 | 0.0000% |

## Round 2 method

We replayed the same public corpus on one dev L4 using the Round 1 image,
locked packages and model settings described below. We verified MPS client
counts during each timed arm and the 7G limit and expandable allocator in
every three-worker process. Each worker warmed on the first eight units
before timing. The manifest, decoded PCM hashes and Python control outputs
matched Round 1. We measured one run per arm, including fill and drain.
All eight arms completed 7,054.98 audio seconds. No customer data or production
service was involved.

The Go CLI used `--mode real --workers 2` or `3` with `--batch-size 8`.
The normal scheduler sends up to eight ready units immediately. Each worker
can prepare three flights ahead (24 units at size eight, previously four units),
still subject to the shared 1,800-second and 57,600,000-byte limits. With
`--batch-size 1` the preparation limit stays at four. Compare Round 2 to
its own controls because both the packing and the overlap capacity changed.
The 1.8-second simulation delays each unit during preparation. The checked
workerd path spends its grant at dispatch and was not timed in Round 2.

Benchmark-only code supplied the declared language per ordinal, checked
PCM hashes, recorded membership and collected results. The fixed diagnostic
gave the same Go socket adapter and Python worker the control's 31 ordered
groups of eight, bypassing dynamic ready selection. Its throughput measures
that diagnostic only. The timed dynamic runs used the regular scheduler.
All runs retained the model's independent eight-window batch size.

Exact matches include word text and clocks, speaker fields, full diarization,
VAD and silence outcomes. WER is the sum of per-unit edit distances on
unmodified word tokens divided by the control's 5,823 words. DER uses
optimal speaker matching per unit, no forgiveness collar, overlap included,
and 2,055.85 reference speaker-seconds. Both measure disagreement with
Python. Neither measures accuracy against human annotations. Text, clocks
only and turn changes count units, and turn changes can overlap word changes.
All dispositions, 124 silence outcomes, speech spans and speech durations
matched. A separate strict Silero check matched all 1,267 spans on both
decode paths.

## Round 1 — single-unit dispatch

**Gate failed. Keep #28315 in Draft.** The three-worker raw run was fastest
and fit both memory limits. Every Go arm matched only 194 of 248 reference
outputs. With two workers and no simulated I/O, Go was 5.9% slower than Python.
Comparing raw Go directly with the delayed reference overstates the benefit.

Measured 2026-12-13 04:11–04:27 UTC on `d2ea73dd1d5d` with the worker
environment fix below and temporary replay instrumentation. All arms completed
7,054.98 seconds with zero execution errors. Exact matches refer to the first row.

| Arm | Wall s | audio-h/L4-h | GPU mean | VRAM peak MiB | Host peak GiB | Exact matches | Errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python 2 × depth 3, claim 3.2 s | 37.357 | 188.86 | 61.3% | 11,939 | 15.08 | Reference | 0 |
| Python 2 × depth 3, raw | 26.625 | 264.98 | 84.7% | 11,855 | 15.24 | 248/248 | 0 |
| Go 2, raw | 28.305 | 249.25 | 81.3% | 10,491 | 13.92 | 194/248 | 0 |
| Go 3, raw, 7G | 23.115 | 305.21 | 93.1% | 15,390 | 17.79 | 194/248 | 0 |
| Go 2, 1.8 s in preparation | 57.604 | 122.47 | 40.5% | 10,491 | 14.07 | 194/248 | 0 |
| Go 3, 1.8 s in preparation, 7G | 38.958 | 181.09 | 59.2% | 15,390 | 18.76 | 194/248 | 0 |
| Go 2, 1.8 s at dispatch | 250.141 | 28.20 | 11.5% | 10,491 | 14.10 | 194/248 | 0 |
| Python 2 × depth 3, raw, one unit per flight | 30.539 | 231.02 | 74.5% | 10,875 | 15.19 | 194/248 | 0 |

The 1.8 s delay models admission latency. For the [checked workerd path](../../../../backend-go/internal/adapters/gpuipc/run.go),
the relevant two-worker measurement is **28.20**, since authorization occupies
a worker slot. The 122.47 result assumes authorization can overlap preparation.

### What changed the outputs

The two eight-unit Python runs agreed exactly. Switching Python to one unit
per flight reproduced the Go results on all 248 units. The Python reference
packs ASR windows across units, whereas the Round 1 socket runner called
`process_batch([item])`. Round 2 tests both dynamic and reference grouping.
This isolates a grouping effect on this corpus. Neither transcript was scored
against ground truth.

- Word text differed on 15 units. Another 39 kept the same text with changed
  word clocks, up to 320 ms. The total word count changed from 5,823 to 5,846.
- One of those 54 units also changed speaker turns. Each run had 565 turns.
- All 124 silence outcomes, all other dispositions, Pyannote speech spans and
  speech seconds matched. Exact comparison included word clocks, speaker
  fields, full diarization, provider and silence metadata per unit.

A separate untimed Silero ONNX check compared both decoded PCM paths on all
248 units. All 1,267 strict VAD spans matched, with speech on 124 units. The
timed worker uses Pyannote for primary VAD and Silero for strict checks.

### Worker configuration

The Go launcher omitted the CUDA MPS client limit, PyTorch allocator options
and the worker's silence and validation disposition settings. The launcher now forwards
those four settings to model processes. Credentials stay outside the
worker environment. The regression test failed before the fix and passed
afterward. No deployment, serving configuration or policy change.

### Measurement

One warmed replay per arm on the same dev G2 node with one L4, six CPUs and
26 GiB of container RAM. We synced the worker image to the PR's batch lock and
used the pinned Parakeet TDT v3 BF16, Pyannote community-1 FP32 segmentation
and WeSpeaker embedding pipeline. Model batch size was eight with CUDA graphs.
We confirmed the MPS server and client count during each timed run. Three-client
runs also confirmed the 7G cap and expandable PyTorch segments in the children.

The public corpus yielded 248 units (7,054.98 seconds, 220 English, 20 German,
eight Spanish). The reference used `bench_mp.py --procs 2 --lanes 3 --claim 3.2`
with flights of eight and the harness's simulated storage and admission costs.
The raw Python comparison removed those sleeps. For Go, benchmark-only
instrumentation supplied each unit's declared language, warmed each process
with the first eight units and collected replies by ordinal. The local arms
checked PCM hashes at the socket. The dispatch arm carried language through
the checked frame. The standard local CLI accepts one language and
discards results. No workerd service, queue, real HTTP request or customer data
was involved.

Timing covers fill through drain after warm-up. Throughput is completed audio
seconds divided by wall seconds on one L4. GPU utilization is the timed mean.
Peak memory includes model load and warm-up, sampled every 500 ms with
`nvidia-smi` and cgroup `memory.current`. Peaks are sampled lower bounds.
Admission experiments inject 1.8 seconds once per unit. The local replay can
overlap this wait with other work during preparation. The checked lease spends
it after a worker is assigned, with no added latency for subsequent rechecks.

[Real-model replay](../../../../backend-go/internal/gpufeed/README.md#dev-l4-qualification)
uses the pinned local worker and in-memory PCM. The optional
[dev workerd adapter](../../../../backend-go/internal/adapters/workerdclient/README.md)
owns HTTP, renewal, generation-pinned encrypted objects and fenced settlement.
The [private socket](../../../../backend-go/internal/adapters/gpuipc/README.md)
carries dispatch checks and per-unit results.
