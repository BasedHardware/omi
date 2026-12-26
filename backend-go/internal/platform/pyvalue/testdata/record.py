"""Run with backend/.venv/bin/python to refresh scalar expectations."""

import json
import math
import sys
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError


def parse_bool(value):
    try:
        return boolean.validate_python(value)
    except ValidationError:
        return None


boolean = TypeAdapter(bool)
flags = [None, False, True, 0, 1, -1, 2, 0.0, 1.0, 0.5, [], {}, "", " yes", "0.0", "2"]
for word in "0 1 on off true false y n yes no t f".split():
    flags.extend(dict.fromkeys([word, word.upper(), word.title()]))
numbers = [0.0, -0.0, 1.0, -1.25, 1e-5, 1e15, math.ulp(0.0), sys.float_info.max]
for edge in (1e-4, 1e16):
    for value in [math.nextafter(edge, 0), edge, math.nextafter(edge, math.inf)]:
        numbers.extend([value, -value])
strings = ["", '"\\/<> &', "".join(map(chr, range(32))), "~\x7f\x80", "café東京😀", "\u2028\u2029\uffff\U0010ffff"]
dates = TypeAdapter(datetime)


def date_wire(value):
    try:
        return dates.dump_python(dates.validate_python(value), mode="json")
    except ValidationError:
        return None


epochs = [
    0, 1, -1, 0.0000005, -0.0000005, -1.25, 1.9999996, -1.9999996,
    20_000_000_000, 20_000_000_000.25, 20_000_000_001, -20_000_000_001,
    1700000000123, 1700000000123.5, -1700000000123.5, 1700000000999.5,
    -62135596800000, -62135596800001, 253402300799999, 253402300800000,
]
times = [
    "2026-02-03", "2026-02-03T12:34:56", "2026-02-03 12:34:56",
    "2026-02-03T12:34:56.123456789Z", "2026-02-03T12:34:56.000001+05:30",
    "2026-02-03T12:34:56-08:00", "2026-02-03T12:34:56.0000001Z",
    "2026-02-03T12:34:56+00:00", "2026-02-29", "invalid", "",
]
cases = {
    "epochs": [[v, date_wire(v)] for v in epochs],
    "times": [[v, date_wire(v)] for v in times],
    "bool": [[v, parse_bool(v)] for v in flags],
    "float": numbers,
    "string": strings,
    "compact": json.dumps({"x": strings}, separators=(",", ":")),
}
Path(__file__).with_name("values.json").write_text(json.dumps(cases, separators=(",", ":")) + "\n")
