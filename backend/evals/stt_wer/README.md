# STT error-rate eval

Gates a speech-to-text swap (for example Soniox to Parakeet) on public audio: word error rate (WER), character error
rate for Chinese, Japanese and Korean (CER), and a mixed rate for code-switched speech (MER: each CJK character and each
Latin word is one token). Promoted from the 2026-11-27 multilingual STT lab run (FLEURS dev in 12 languages and
ASCEND Mandarin/English, Soniox, Velma, Whisper and Parakeet).

Only public audio goes in: FLEURS, ASCEND, LibriSpeech. No user audio, and no audio or transcripts in Git. The
scores files hold counts and rates only.

| file | what |
|---|---|
| `score.py` | NFKC normalisation, tokens per metric, edit distance, pooled per-set rates; `--out` writes numbers-only JSON |
| `run.py` | transcribes blocks with one engine, resumable, spend-capped (`--budget-usd`, default $0.50, fail closed) |
| `compare.py` | candidate engine against a base engine per set; exit 1 on a regression past `--tolerance` |

## Blocks

`run.py` reads a JSON list of `{block, set, path, reference, seconds}`, each `path` a 16 kHz mono PCM16 WAV built
outside the repository (the lab's `prep.py` joins utterances into blocks of at most 60 s with 0.4 s of silence, close
to the files production transcribes). A block may set `metric` to override the per-set default.

## Run it

From `backend/`, in the backend venv.

```sh
# Vendor engines use production's own clients; the key comes from a 0600 file (or SONIOX_API_KEY / MODULATE_API_KEY).
python -m evals.stt_wer.run --blocks /data/stt/blocks.json --engine soniox --key-file ~/.omi/soniox.key \
  --budget-usd 0.5 --out /data/stt/out/soniox.jsonl
# Parakeet: production's batch model on this CPU through testing.pipeline_lab.cassette.local_parakeet ($0). Needs
# the optional local-STT venv in OMI_PIPELINE_LAB_LOCAL_STT_PYTHON (see that module's docstring).
python -m evals.stt_wer.run --blocks /data/stt/blocks.json --engine parakeet --out /data/stt/out/parakeet.jsonl

python -m evals.stt_wer.score /data/stt/blocks.json /data/stt/out/*.jsonl --out /data/stt/scores.json
python -m evals.stt_wer.compare /data/stt/scores.json --base soniox --candidate parakeet --tolerance 0.01

# All of it in one command, numbers-only receipt:
python -m testing.pipeline_lab.quality_eval ab --suite wer --blocks /data/stt/blocks.json --work /data/stt/ab \
  --base soniox --candidate parakeet --base-key-file ~/.omi/soniox.key --out /tmp/wer-ab.json
```

Spend: each block reserves its audio hours at `config/rate_card_v2.json`'s transcription rate before it is sent
(Soniox $0.12 and Velma $0.06 per audio hour; local Parakeet $0). A block that would pass the cap is not sent and
the run exits 3. A rerun skips blocks already in the output and counts their cost against the cap.

## Reading the numbers

- Numbers are not normalised ("40" against "forty"), which inflates every engine a little.
- FLEURS is read speech, so real conversations score worse. The ranking between engines is the part that transfers.
- Parakeet TDT 0.6b v3 supports 25 European languages. On other languages it scores near 100%, which says the
  language is unsupported, not that the engine is broken. Compare engines only on the sets both serve.
- About ten minutes per set gives directional numbers: treat a gap of a point or two as noise.

Tests: `tests/unit/test_stt_wer_eval.py` (synthetic text, injected engines, no audio).
`python -m testing.pipeline_lab.quality_eval ci` runs the scorer self-check.
