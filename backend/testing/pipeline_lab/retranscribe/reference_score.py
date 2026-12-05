"""Score timed transcripts against other recorders of the same conversation. Pure: no I/O.

Used to hill-climb transcription settings on a conversation that other devices (or apps) also recorded:
each reference device's transcript is a noisy witness. A hypothesis is scored per minute against the
tokens at least two references agree on (consensus recall) and against the union of the references
(precision). Devices' clocks drift by minutes over an hour, so each reference is first warped onto an
anchor transcript's clock with block-wise offsets; every hypothesis that shares the anchor's audio clock
(all arms of one experiment) is then scored on equal terms.

Tokens: lowercased Latin words and CJK character bigrams inside a CJK run (a single-character run counts
as one token), so spacing conventions (``我们 roadmap``, ``我 们``) do not matter.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Optional, Sequence

Timed = Sequence[tuple[float, str]]

_CJK = '㐀-䶿一-鿿豈-﫿'
_TOKEN = re.compile(rf"[{_CJK}]+|[a-z0-9]+(?:'[a-z]+)?")
_CJK_GAP = re.compile(rf'(?<=[{_CJK}])\s+(?=[{_CJK}])')
_IS_CJK = re.compile(rf'[{_CJK}]')
# Scripts a Mandarin/English conversation should never produce: Hangul and Vietnamese-only letters.
WRONG_SCRIPT = re.compile(r'[가-힯ᄀ-ᇿ]|[ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]', re.IGNORECASE)


def tokens(text: str) -> list[str]:
    out: list[str] = []
    for tok in _TOKEN.findall(_CJK_GAP.sub('', (text or '').lower())):
        if _IS_CJK.match(tok):
            out.extend([tok] if len(tok) == 1 else [tok[i : i + 2] for i in range(len(tok) - 1)])
        else:
            out.append(tok)
    return out


@dataclass(frozen=True)
class Window:
    start: float  # epoch seconds, inclusive
    end: float  # epoch seconds, exclusive

    def minute(self, t: float) -> Optional[int]:
        return int((t - self.start) // 60) if self.start <= t < self.end else None


def buckets(items: Timed, window: Window) -> dict[int, Counter]:
    out: dict[int, Counter] = {}
    for t, text in items:
        m = window.minute(t)
        if m is not None:
            out.setdefault(m, Counter()).update(tokens(text))
    return out


def _near(b: Mapping[int, Counter], m: int, slack: int = 1) -> Counter:
    c: Counter = Counter()
    for k in range(m - slack, m + slack + 1):
        c.update(b.get(k, {}))
    return c


def consensus(refs: Sequence[Mapping[int, Counter]]) -> dict[int, Counter]:
    """Per minute, tokens one reference heard that another heard within a minute of it (a single
    reference is its own consensus)."""
    if len(refs) == 1:
        return {m: Counter(c) for m, c in refs[0].items() if c}
    out: dict[int, Counter] = {}
    for m in sorted(set().union(*refs)) if refs else []:
        c: Counter = Counter()
        for i, rb in enumerate(refs):
            for tok, n in rb.get(m, {}).items():
                if any(_near(other, m).get(tok) for j, other in enumerate(refs) if j != i):
                    c[tok] = max(c[tok], n)
        if c:
            out[m] = c
    return out


def recall(hyp: Mapping[int, Counter], ref: Mapping[int, Counter], minutes=None) -> float:
    hit = total = 0
    for m, counts in ref.items():
        if minutes is not None and m not in minutes:
            continue
        near = _near(hyp, m)
        for tok, n in counts.items():
            total += n
            hit += min(n, near.get(tok, 0))
    return hit / total if total else 0.0


def precision(hyp: Mapping[int, Counter], refs: Sequence[Mapping[int, Counter]], minutes=None) -> float:
    hit = total = 0
    for m, counts in hyp.items():
        if minutes is not None and m not in minutes:
            continue
        pool: Counter = Counter()
        for rb in refs:
            for tok, n in _near(rb, m).items():
                pool[tok] = max(pool[tok], n)
        for tok, n in counts.items():
            total += n
            hit += min(n, pool.get(tok, 0))
    return hit / total if total else 0.0


def score(hyp: Timed, refs: Mapping[str, Timed], window: Window, minutes=None) -> dict[str, float]:
    ref_b = [buckets(items, window) for items in refs.values()]
    hyp_b = buckets(hyp, window)
    r = recall(hyp_b, consensus(ref_b), minutes)
    p = precision(hyp_b, ref_b, minutes)
    return {
        'consensus_recall': r,
        'precision': p,
        'f1': 2 * r * p / (r + p) if r + p else 0.0,
        'minutes_with_text': sum(1 for m, c in hyp_b.items() if c and (minutes is None or m in minutes)),
    }


def covered_minutes(intervals: Iterable[Sequence[float]], window: Window, at_least: float = 45.0) -> set[int]:
    """Minutes of the window with at least ``at_least`` seconds inside the given [start, end) intervals
    (for example, where one recorder actually has audio), so capture gaps and recognition are separable."""
    seconds: Counter = Counter()
    for start, end in intervals:
        t = max(float(start), window.start)
        while t < min(float(end), window.end):
            m = window.minute(t)
            nxt = min(float(end), window.start + (m + 1) * 60, window.end)
            seconds[m] += nxt - t
            t = nxt
    return {m for m, n in seconds.items() if n >= at_least}


def wrong_script_chars(hyp: Timed) -> int:
    return sum(len(WRONG_SCRIPT.findall(text)) for _t, text in hyp)


# ------------------------------------------------------------------------------------------ clock alignment


def _agreement(device: Mapping[int, Counter], anchor: Mapping[int, Counter]) -> Optional[float]:
    hit = total = 0
    for m, counts in device.items():
        here = anchor.get(m, {})
        for tok, n in counts.items():
            total += n
            hit += min(n, here.get(tok, 0))
    return hit / total if total > 50 else None


def offsets(
    device: Timed,
    anchor: Timed,
    window: Window,
    *,
    block: float = 600,
    step: float = 300,
    search: Iterable[int] = range(-300, 301, 5),
    floor: float = 0.15,
) -> list[tuple[float, int]]:
    """(block centre, best offset in seconds) where the device agrees with the anchor at all."""
    search = list(search)
    # Tokenize once; each offset only re-buckets (time, tokens) pairs.
    device_tokens = [(t, tokens(text)) for t, text in device]
    points = []
    t = window.start
    while t < window.end:
        part = Window(t, t + block)
        anchor_part = [x for x in anchor if t <= x[0] < t + block]
        if len(anchor_part) >= 20:
            anchor_b = buckets(anchor_part, part)
            best = None
            for o in search:
                shifted: dict[int, Counter] = {}
                for s, toks in device_tokens:
                    m = part.minute(s + o)
                    if m is not None:
                        shifted.setdefault(m, Counter()).update(toks)
                g = _agreement(shifted, anchor_b)
                if g is not None and (best is None or g > best[0]):
                    best = (g, o)
            if best and best[0] > floor:
                points.append((t + block / 2, best[1]))
        t += step
    return points


def warp(points: Sequence[tuple[float, int]]) -> Callable[[float], float]:
    """Median-of-three smoothed, piecewise-linear time map; identity when there is no evidence."""
    if not points:
        return lambda s: s
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    sm = [sorted(ys[max(0, i - 1) : i + 2])[len(ys[max(0, i - 1) : i + 2]) // 2] for i in range(len(ys))]

    def shift(s: float) -> float:
        if s <= xs[0]:
            return s + sm[0]
        if s >= xs[-1]:
            return s + sm[-1]
        for i in range(len(xs) - 1):
            if xs[i] <= s <= xs[i + 1]:
                w = (s - xs[i]) / (xs[i + 1] - xs[i])
                return s + sm[i] * (1 - w) + sm[i + 1] * w
        return s

    return shift


def align(refs: Mapping[str, Timed], anchor: Timed, window: Window) -> dict[str, list[tuple[float, str]]]:
    out = {}
    for name, items in refs.items():
        shift = warp(offsets(items, anchor, window))
        out[name] = [(shift(t), text) for t, text in items]
    return out


def leave_one_out(
    systems: Mapping[str, Timed], refs: Mapping[str, Timed], window: Window, minutes=None
) -> dict[str, dict[str, dict[str, float]]]:
    """Every system against all references, and against every subset that leaves one reference out, so
    a hypothesis and each reference device are compared on the same column."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    names = sorted(refs)
    for system, items in systems.items():
        if system not in refs:
            out.setdefault(system, {})['+'.join(names)] = score(items, refs, window, minutes)
    for left_out in names:
        column = {n: refs[n] for n in names if n != left_out}
        key = '+'.join(sorted(column))
        for system, items in systems.items():
            if system in column:
                continue
            out.setdefault(system, {})[key] = score(items, column, window, minutes)
    return out
