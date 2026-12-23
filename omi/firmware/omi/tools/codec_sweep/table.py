"""Render sweep.py JSON and m33/run.sh output as the report's Markdown table."""

import json
import sys

from codec import LOWDELAY
from sweep import BASELINE

SCENES = ("clean", "pendant", "far_quiet", "babble_5db")


def main():
    report = json.load(open(sys.argv[1]))
    cpu = {}
    for line in open(sys.argv[2]):
        if line.startswith("RESULT"):
            app, rate, complexity, dtx, _, stack, mean, peak, *_ = map(int, line.split()[1:])
            cpu[app, rate, complexity] = (mean, peak, stack)
    base_cpu = cpu[BASELINE[:3]][0]

    def mean(row, key):
        return sum(row["scenes"][s][key] for s in SCENES) / len(SCENES)

    rows = {tuple(r["config"]): r for r in report["configs"]}
    base = rows[BASELINE]
    points = {
        c: (mean(r, "opus_mb_h"), cpu[c[:3]][0], mean(r, "wer") if "wer" in r["scenes"]["clean"] else -mean(r, "pesq"))
        for c, r in rows.items()
    }

    def pareto(c):
        return not any(all(a <= b for a, b in zip(points[o], points[c])) and points[o] != points[c] for o in points)

    print(
        "| Setting | Opus MB/h | vs now | Stored vs now | Flash vs now | Airtime vs now | M33 instr. vs now | Stack B |",
        end="",
    )
    print(" PESQ | Far PESQ | STOI | WER clean/pendant/far/babble % | Far WER change, 95% CI | Pareto |")
    print("| --- |" + " ---: |" * 12 + " --- |")
    for c, r in sorted(rows.items(), key=lambda x: (-x[0][0], *x[0][1:])):
        if c[0] == LOWDELAY and c[3]:
            continue  # byte-identical to the row without DTX
        far = r["scenes"]["far_quiet"]
        ratio = [mean(base, k) / mean(r, k) for k in ("opus_mb_h", "stored_mb_h", "flash_mb_h", "airtime_s_h")]
        wer = "/".join(f"{r['scenes'][s]['wer']:.1f}" for s in SCENES) if "wer" in far else "-"
        ci = "{:+.1f} to {:+.1f}".format(*far["wer_delta_ci"]) if "wer" in far else "-"
        print(
            f"| {r['label']} | {points[c][0]:.2f} | " + " | ".join(f"{v:.2f}x" for v in ratio),
            f"{cpu[c[:3]][0] / base_cpu:.2f}x | {cpu[c[:3]][2]} | {mean(r, 'pesq'):.2f} | {far['pesq']:.2f}",
            f"{mean(r, 'stoi'):.3f} | {wer} | {ci} | {'yes' if pareto(c) else ''} |",
            sep=" | ",
        )


if __name__ == "__main__":
    main()
