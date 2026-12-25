#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
python3 - "$here/../../src/lib/core/transport.c" "$out/broadcast.inc" <<'PYTHON'
import sys
from pathlib import Path
source = Path(sys.argv[1]).read_text()
start = "void broadcast_battery_level(struct k_work *work_item)\n{"
end = "\n#endif"
assert source.count(start) == 1
block = source[source.index(start):]
output = Path(sys.argv[2])
output.write_text(block[:block.index(end)])
start = source.index("static int8_t charging_status_last_notified")
output.with_name("charging.inc").write_text(source[start:source.index("K_WORK_DELAYABLE_DEFINE(battery_work", start)])
PYTHON
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -Wno-unused-parameter -fsanitize=undefined -fno-sanitize-recover=all \
  -I"$here/stubs" -I"$out" "$here/test_battery.c" "$here/../../src/lib/core/battery_soc.c" "$here/../../src/lib/core/battery_guard.c" -o "$out/battery"
"$out/battery"
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -Wno-unused-parameter -fsanitize=undefined -fno-sanitize-recover=all \
  -I"$out" "$here/test_broadcast.c" -o "$out/broadcast"
"$out/broadcast"
python3 - "$here/../../src/lib/core/button.c" "$out/shutdown.inc" <<'PYTHON'
import sys
from pathlib import Path
source = Path(sys.argv[1]).read_text()
Path(sys.argv[2]).write_text(source[source.index("static atomic_t shutting_down;"):source.index("void force_button_state(")])
PYTHON
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -I"$out" "$here/test_shutdown.c" -o "$out/shutdown"
"$out/shutdown"
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -I"$here/stubs" "$here/test_adc.c" -o "$out/adc"
"$out/adc"
