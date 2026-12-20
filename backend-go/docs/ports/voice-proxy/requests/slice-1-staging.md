# Captain handoff for voice-proxy Slice 1

V1–V7 are dark on the merged apid foundation.
V1–V4 declare Firebase UID and admin-key UID auth with the deletion gate. V5–V7 are public.
All seven use the shell's no-limit policy. PATCH uses a 1 MiB shell body bound.
V8–V12 remain on Python.

## Wiring

- Build the unit with `voiceproxy.Unit(ports)`. Each port
  receives the shell's `apix.Call`. Use `voiceproxystore.NewVoicePrefs(dataPlaneDocs)` for
  fenced reads and merge writes to `users/{uid}`, and
  `voiceproxystore.NewReleases(customerDocs, clock, invalidDocumentCounter.Inc)` for
  `desktop_releases`. Keep one release adapter per process.
- Leave `ApprovalA` false and omit `Models` in the serving unit until **Approval A** and the existing
  `ARTIFICIALANALYSIS_API_KEY` grant land. Afterward, set `ApprovalA` and inject the key and an `httpx.Client`
  bound to `voiceproxystore.ArtificialAnalysisOrigin` with `ArtificialAnalysisTimeout` into
  `voiceproxystore.NewArtificialAnalysis(true, key, client)`. Pass the adapter to
  `voiceproxystore.NewModelPick(clock, upstream)`. Use one model picker per process. G1–G3
  also gate tenant traffic.
- Mount the parity unit with `k.Serve` and use `k.Providers["artificialanalysis"]` as the
  loopback upstream and a synthetic key. Use `NewModelPick(clock, nil)` for the no-key
  vector. Use `ApprovalA: true` only with the test stub or no-key fixture in parity.
- Add the `gp-45-stt-tts-proxy` / `voice-proxy` row to `lanes.tsv`. Paths are
  `backend-go/internal/api/voiceproxy`, `backend-go/internal/adapters/voiceproxystore`,
  and `backend-go/docs/ports/voice-proxy`. When wiring the unit, register
  `backend-go/cmd/apid/mount_voiceproxy.go`, `backend-go/cmd/parityd/unit_voice-proxy.go`,
  and `backend-go/parity/corpus/voice-proxy` with the same owner.
- Register the seven `vp-*` rules from rev 2 in `parity/units.json`. The 43 inputs are
  under `internal/api/voiceproxy/testdata/slice-1`. Their `then` fields await recording.
  `slice-1-wire.json` supplies local byte assertions, including XML from the Python helper.
  The recorder needs an Artificial Analysis stub redirect and no-key case config. Bind
  Python V4's clock to `given.clock` for the replay. The existing timestamp rule accepts
  Unix seconds but replaces only timestamps within each side's actual execution window.
  Use an explicit 599 stub row for recording because the recorder rejects unmatched calls.
  The model cache sequence is covered by a Go race test with a controlled clock.

## Departure ruling

Review the PATCH bound, model retry delay and both snapshot departures before cutover. V5–V7 may serve the last complete
snapshot on a refresh failure, and a release create or promotion may take up to 60 seconds
to appear in Go.

## Slice 1 parity review against Python c3ea45e9fcdc

- V1–V3 use the same 30 voices and exact-match fallback. V2 reads a user document and
  V3 merges only `assistant_voice_id`, with deletion fences. All seven routes have zero
  route-specific Redis operations. GET bodies are ignored. Python's PATCH schema has
  no explicit size limit. Keep the staging cap of 1 MiB (413 above it) as a departure.
  PATCH accepts JSON with no media type, application/json or application/*+json.
- V4 remains unmounted in serving pending Approval A and the grant. Parity uses a
  loopback stub. Age is measured from fetch start. Exactly 24 hours is still fresh.
  Cold failure caches the fallback. Warm failure preserves the wire timestamp.
  Go waits another 24 hours before retrying, while Python retries on the next stale request.
- V5–V7 retry a failed cold read on the next request. A complete snapshot, including
  an empty one, retains the 60-second refresh window and fallback pending the ruling
  above. Cancellation during refresh publishes no result.
