# CV1 Opus codec sweep

Runs the firmware's own Opus 1.2.1 sources, `config.h` and 440-byte record packer on the host, and scores each encoder
setting on bytes, speech quality and word error rate. Results: [2026-12-22 report](../../docs/2026-12-22-cv1-opus-codec-sweep.md).
It never touches hardware.

Needs a C compiler, libopus (`brew install opus` or `apt install libopus0`) and [uv](https://docs.astral.sh/uv/).
From this directory:

```sh
# Framing and decoder checks, about 20 s. LIBOPUS=/path selects another decoder.
uv run --no-project --with numpy --with pytest pytest -p no:cacheprovider test_codec_sweep.py

# Bytes, PESQ and STOI on clips already in the repository.
uv run --no-project --with-requirements requirements.txt python sweep.py --out results.json

# The report's run: adds word error rate. Apple silicon; about 1 min per setting; resumes from --out if interrupted.
curl -O https://www.openslr.org/resources/12/dev-clean.tar.gz && tar xzf dev-clean.tar.gz
uv run --no-project --with-requirements requirements.txt --with parakeet-mlx \
  python sweep.py --out results.json --librispeech LibriSpeech/dev-clean --asr

# Instruction count, stack and state size on an emulated Cortex-M33 (Docker). Input: 16 kHz mono s16le, up to 60 s.
m33/run.sh clip.pcm > m33.txt
uv run --no-project --with-requirements requirements.txt python table.py results.json m33.txt
```

QEMU counts instructions, not cycles. Use its ratios to rank settings, never as nRF5340 CPU or battery figures.
