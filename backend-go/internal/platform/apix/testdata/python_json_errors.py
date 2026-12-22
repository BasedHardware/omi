"""Record CPython 3.11 json.loads errors for TestPyDecodeErrorMatchesCPython.

Run from backend/ with its venv (Python 3.11, the production image):
    .venv/bin/python ../backend-go/internal/platform/apix/testdata/python_json_errors.py \
        > ../backend-go/internal/platform/apix/testdata/python_json_errors.json
"""

import json, random, sys
random.seed(9189)
hand = ['{"completed": tru', '{"a": nope}', '{"é":1,}', '{"é":', '{', '{}{}', '  ', '', '[', '[1,', '[1,]', '[1 2]', '{"a" 1}', '{"a":1 "b":2}',
 '{"a":1,', '{,}', '{"a":}', '"abc', '"a\\', '"a\\x"', '"\\u12"', '"\\u12G4"', '"\\ud800\\u12G4"', '"\\ud800\\u"', '"a\nb"', '"\t"',
 '01', '1.', '1e', '1e+', '-', '-a', '.5', '+1', 'nul', 'True', 'NaN', '[NaN]', '-Infinity', 'Infinity x', '[-]', '{"a":[1,{"b":}]}',
 '{"a":"\\u00e9\\ud83d\\ude00"} x', 'é', '"é', '[1,2,3]]', '{"a":1}}', 'null null', '[1e5, 2.5E-3, -0]', ' \t\n{ "a" : 1 } \r\n', '{"a":1, }', '[ , 1]', '[[[[', '{"a":{"b":', 'tru', 'fals', '"\\', '"\\u', '"\\u0041']
base = ['{"completed": true, "acquisition_source": "ads", "n": [1, 2.5, -3e2, null, false], "s": "x\\u00e9\\n"}',
        '[{"a": {"b": [1, {"c": "d"}]}}, "é", 0, -0.5]']
chars = list('{}[]:,"\\ \nabcdeftnul0123456789.-+eEuxé')
fuzz = set()
while len(fuzz) < 600:
    s = list(random.choice(base))
    for _ in range(random.randint(1, 3)):
        op = random.random(); i = random.randrange(len(s)+1)
        if op < .4 and s: del s[min(i, len(s)-1)]
        elif op < .8: s.insert(i, random.choice(chars))
        else: s = s[:i]
    fuzz.add(''.join(s))
out = []
for t in hand + sorted(fuzz):
    try:
        json.loads(t); out.append({"text": t, "ok": True})
    except json.JSONDecodeError as e:
        out.append({"text": t, "msg": e.msg, "pos": e.pos})
    except RecursionError:
        pass
json.dump(out, sys.stdout, ensure_ascii=False, indent=0)
