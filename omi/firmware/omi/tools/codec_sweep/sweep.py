"""Sweep the CV1 firmware's Opus settings on the host. See README.md."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import itertools
import json
from pathlib import Path
import re
import tempfile

import numpy as np
from pesq import pesq
from pystoi import stoi

import corpus
from codec import FRAME, LOWDELAY, RATE, VOIP, Decoder, FirmwareOpus

BITRATES = (12000, 16000, 20000, 24000, 32000)
COMPLEXITIES = (0, 1, 3, 5)
CONFIGS = [
    (app, bitrate, complexity, dtx)
    for app, bitrate, complexity, dtx in itertools.product((LOWDELAY, VOIP), BITRATES, COMPLEXITIES, (False, True))
]
BASELINE = (LOWDELAY, 32000, 3, False)
FRAMES_PER_HOUR = 50 * 3600
RECORD_BYTES = 444  # 440-byte payload plus the 4-byte timestamp
DTX_BYTES = 2  # backend/routers/listen/receiver.py drops live packets this short


def label(cfg):
    app, bitrate, complexity, dtx = cfg
    return f"{'CELT' if app == LOWDELAY else 'SILK'} {bitrate // 1000}k c{complexity}{' DTX' if dtx else ''}"


def airtime_us(payload):
    """One LE 2M notification: preamble 2, address 4, header 2, L2CAP 4, ATT 3, Omi 3, MIC 0, CRC 3 bytes
    at 4 us each, then the inter-frame space, the central's empty reply and another space."""
    return (2 + 4 + 2 + 4 + 3 + 3 + payload + 3) * 4 + 150 + 11 * 4 + 150


def align(reference, decoded):
    """Remove the codec delay found by cross-correlation (0 to 20 ms)."""
    ref, dec = reference[: RATE * 20].astype(float), decoded[: RATE * 20].astype(float)
    lags = [float(np.dot(ref[: len(ref) - FRAME], dec[k : len(dec) - FRAME + k])) for k in range(FRAME)]
    lag = int(np.argmax(lags))
    return np.concatenate([decoded[lag:], np.zeros(lag, decoded.dtype)]), lag


def _quality(args):
    reference, decoded = args
    ref, dec = reference.astype(float) / 32768, decoded.astype(float) / 32768
    return pesq(RATE, ref, dec, "wb"), stoi(ref, dec, RATE)


def bytes_per_hour(packets, records):
    n = len(packets)
    size = sum(map(len, packets))
    scale = FRAMES_PER_HOUR / n
    return {
        "opus_mb_h": size * scale / 1e6,
        "stored_mb_h": (size + 4 * n) * scale / 1e6,  # omi-wal container: 4-byte length per packet
        "flash_mb_h": len(records) * RECORD_BYTES * scale / 1e6,
        "airtime_s_h": sum(airtime_us(len(p)) for p in packets) * scale / 1e6,
        "dtx_s_h": sum(len(p) <= DTX_BYTES for p in packets) * scale / 50,
    }


def normalize(text):
    return re.sub(r"[^a-z' ]", " ", text.lower().replace("-", " ")).split()


def word_errors(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


class Asr:
    """Parakeet TDT 0.6B v3 through MLX: the model family the backend self-hosts."""

    def __init__(self):
        import mlx.core as mx
        from parakeet_mlx import from_pretrained
        from parakeet_mlx.audio import get_logmel

        self.mx, self.logmel = mx, get_logmel
        self.model = from_pretrained("mlx-community/parakeet-tdt-0.6b-v3")

    def errors(self, audio, spans, texts):
        out = []
        for (a, b), text in zip(spans, texts):
            clip = self.mx.array(audio[max(0, a - 1600) : b + 1600].astype(np.float32) / 32768)
            mel = self.logmel(clip, self.model.preprocessor_config)
            out.append(word_errors(normalize(text), normalize(self.model.generate(mel)[0].text)))
        return out


def bootstrap(errors, base, words, rounds=2000):
    """95% interval of the WER change against the baseline, resampling utterances."""
    rng = np.random.default_rng(1)
    delta, words = np.subtract(errors, base), np.asarray(words)
    picks = rng.integers(0, len(delta), (rounds, len(delta)))
    return [float(v) for v in np.percentile(delta[picks].sum(1) / words[picks].sum(1) * 100, [2.5, 97.5])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="results JSON; an interrupted run resumes from it")
    parser.add_argument("--librispeech", type=Path, help="extracted LibriSpeech/dev-clean; default: repo fixtures")
    parser.add_argument("--asr", action="store_true", help="add word error rate (Apple silicon, needs --librispeech)")
    args = parser.parse_args()
    if args.asr and not args.librispeech:
        parser.error("--asr needs --librispeech for ground-truth text")

    utterances = corpus.librispeech_utterances(args.librispeech) if args.librispeech else corpus.fixture_utterances()
    texts = [u[2] for u in utterances]
    scenes = [(name, corpus.pcm16(x), spans) for name, x, spans in corpus.scenes(utterances)]
    chatter, marks = corpus.backchannels()
    chatter, tone = corpus.pcm16(chatter), corpus.pcm16(corpus.room_tone())
    decoder, asr = Decoder(), Asr() if args.asr else None
    words = [len(normalize(t)) for t in texts] if asr else []
    report = {
        "decoder": decoder.version,
        "utterances": len(utterances),
        "speech_seconds": sum(len(u[1]) for u in utterances) / RATE,
        "words": sum(words),
        "backchannels": len(marks),
        "configs": [],
    }
    previous = json.loads(args.out.read_text()) if args.out.exists() else None
    if previous and any(previous.get(k) != v for k, v in report.items() if k != "configs"):
        parser.error(f"{args.out} came from a different corpus or decoder")
    if previous:
        report = previous
    elif asr:
        report["uncompressed_wer"] = {}
        for name, pcm, spans in scenes:
            report["uncompressed_wer"][name] = 100 * sum(asr.errors(pcm, spans, texts)) / sum(words)
    done = {tuple(row["config"]) for row in report["configs"]}
    base_errors = {k: v["errors"] for row in report["configs"][:1] for k, v in row["scenes"].items() if asr}
    seen = {}  # CELT ignores DTX here, so identical streams are scored once
    with tempfile.TemporaryDirectory() as tmp, ProcessPoolExecutor() as pool:
        builds = {LOWDELAY: FirmwareOpus(tmp, silk=False), VOIP: FirmwareOpus(tmp, silk=True)}
        for cfg in sorted(CONFIGS, key=lambda c: (c != BASELINE, c[3])):
            if cfg in done:
                continue
            fw = builds[cfg[0]]
            row = {"label": label(cfg), "config": cfg, "scenes": {}}
            for name, pcm, spans in scenes:
                packets = fw.encode(pcm, *cfg)
                key = (name, tuple(packets))
                if key in seen:
                    row["scenes"][name] = seen[key]
                    continue
                records = fw.pack(packets)
                decoded, lag = align(pcm, decoder.decode(packets))
                scores = list(pool.map(_quality, [(pcm[a:b], decoded[a:b]) for a, b in spans]))
                scene = bytes_per_hour(packets, records)
                scene |= {"delay_samples": lag, "pesq": np.mean([s[0] for s in scores])}
                scene |= {
                    "pesq_p10": np.percentile([s[0] for s in scores], 10),
                    "stoi": np.mean([s[1] for s in scores]),
                }
                scene["toc"] = sorted({p[0] for p in packets})
                if asr:
                    errors = asr.errors(decoded, spans, texts)
                    base = base_errors.setdefault(name, errors)
                    scene["wer"] = 100 * sum(errors) / sum(words)
                    scene["errors"] = errors
                    scene["wer_delta_ci"] = bootstrap(errors, base, words)
                row["scenes"][name] = seen[key] = scene
            packets = fw.encode(tone, *cfg)
            records = fw.pack(packets)
            row["room_tone"] = bytes_per_hour(packets, records)
            row["room_tone"]["frames_per_record"] = len(packets) / len(records)
            packets = fw.encode(chatter, *cfg)
            silent = np.array([len(p) <= DTX_BYTES for p in packets])
            row["backchannel"] = {}
            for level in sorted({m[0] for m in marks}, reverse=True):
                cut = [silent[a // FRAME : -(-b // FRAME)].mean() for lv, a, b in marks if lv == level]
                row["backchannel"][str(level)] = {
                    "words": len(cut),
                    "clipped": int(np.sum(np.array(cut) > 0)),
                    "mostly_lost": int(np.sum(np.array(cut) >= 0.5)),
                }
            report["configs"].append(row)
            partial = args.out.with_suffix(".partial")
            partial.write_text(json.dumps(report, indent=1, default=float) + "\n")
            partial.replace(args.out)
            print(row["label"], {k: round(float(v["pesq"]), 2) for k, v in row["scenes"].items()}, flush=True)


if __name__ == "__main__":
    main()
