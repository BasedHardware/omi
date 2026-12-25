#!/usr/bin/env bash
# Checks the models: ./check.sh path/to/tla2tools.jar
# Every configuration must hold, and must fail once any one of its safeguards is switched off.
set -uo pipefail
cd "$(dirname "$0")"
jar=$(realpath "${1:?path to tla2tools.jar}")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bad=0

tlc() { # module, configuration, name, workers
    java -XX:+UseParallelGC -Xmx3g -cp "$jar" tlc2.TLC -noGenerateSpecTE -workers "$4" \
        -metadir "$work/$3" -config "$2" "$1.tla" >"$work/$3.log" 2>&1
    local result=$?
    rm -rf "${work:?}/$3"
    return $result
}

for config in Words WordsLive Cards Notes NotesLive Views; do
    if tlc "${config%Live}" "$config.cfg" "$config" auto; then
        echo "$config: holds, $(grep -oE '[0-9]+ distinct states' "$work/$config.log" | tail -1)"
    else
        echo "$config: FAILS" && bad=1 && cat "$work/$config.log"
    fi
done

fault() { # module, switch
    local name="$1-$2" broken steps
    sed "s/^    $2 = TRUE/    $2 = FALSE/" "$1.cfg" >"$work/$name.cfg"
    tlc "$1" "$work/$name.cfg" "$name" 1 # One worker finds a shortest order.
    broken=$(grep -oE '(Invariant|property) [A-Za-z]+ is violated' "$work/$name.log" | head -1 | cut -d' ' -f2)
    steps=$(grep -oE '^State [0-9]+: <[A-Za-z]+(\([^)]*\))?' "$work/$name.log" | sed -E 's/^State [0-9]+: <//' | tail -n +2)
    if [ -n "$broken" ]; then
        echo "$1 without $2: $broken breaks:" ${steps:-at once}
    else
        echo "$1 without $2: NOT CAUGHT"
    fi
}

for module in Words Cards Notes Views; do
    for switch in $(grep -oE '^    [A-Za-z]+ = TRUE' "$module.cfg" | cut -d= -f1); do
        while [ "$(jobs -rp | wc -l)" -ge 3 ]; do wait -n; done
        fault "$module" "$switch" >"$work/$module-$switch.result" &
    done
done
wait
cat "$work"/*.result
grep -q 'NOT CAUGHT' "$work"/*.result && bad=1
exit $bad
