# Keyless live STT on the local dev stack

`OMI_LOCAL_STT=parakeet make dev-up` starts `local-stt`
(`scripts/dev-harness/dev_harness/local_stt_service.py`): production's pinned
`nvidia/parakeet-tdt-0.6b-v3` checkpoint on CPU, serving the Parakeet service's
`/v3/stream`, `/v1/transcribe` and `/v2/transcribe` wire. The harness points
`HOSTED_PARAKEET_API_URL` at it, enables the plain streaming Parakeet slot, and
drops the offline pre-recorded stub. Runbook:
[local-emulator-manual-qa.md](../../runbooks/local-emulator-manual-qa.md).

## Backend change

The plain streaming slot's language capability was pinned twice: in
`config/stt_provider_policy.py` (`PARAKEET_MODEL_BY_SURFACE`) and as a literal
RNNT model in `utils/stt/live_router.py::_family_supports`. The router now asks
the policy (`parakeet_model_for_surface(STREAMING)`).

`parakeet_model_for_surface` honours `LOCAL_PARAKEET_STREAMING_MODEL` only when
`OMI_ENV_STAGE` is `local` or `offline`, and only for a model the policy already
knows. The harness sets it to the TDT checkpoint the local service runs, so a
multi-language session (the app's default `language=multi`) is admitted. On every
other stage the function returns the pinned RNNT model: production capability,
selection and routing are unchanged.

## Evidence

- `tests/unit/test_stt_provider_policy.py`: the declaration is ignored on `prod`,
  `dev`, empty and unknown stages, and on unknown models; it moves only the
  streaming surface.
- `tests/unit/test_live_router_hardening.py::test_plain_parakeet_slot_capability_follows_the_policy_streaming_model`.
- `make dev-listen-probe` against a local stack: the LibriSpeech release-probe
  clip through `/v4/listen` returns its sentence (recall 1.0) for PCM16 and Opus,
  with `language=en` and `language=multi`.
