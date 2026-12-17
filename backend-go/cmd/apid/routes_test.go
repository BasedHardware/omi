package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// routesFile pins every registered route, one dump row per line, so units added on
// separate branches touch separate lines. `-update` rewrites it from the registry.
const routesFile = "testdata/routes.jsonl"

var updateRoutes = flag.Bool("update", false, "rewrite "+routesFile+" from the registry")

func TestDumpRoutesWithActivity(t *testing.T) {
	var builds int
	d := sample("owner", ModeReadOnly, apix.EffectPureRead, &builds)
	p := &d.Declaration.Routes[0].Policy
	p.Auth, p.Deletion = []apix.AuthClass{apix.AuthFirebaseUser}, apix.GateEnforced
	p.AuthActivity = apix.AuthWithActivityHooks
	reg := registry{d}
	var out bytes.Buffer
	if err := reg.dumpRoutes(&out, ModeReadOnly, nil, nil); err != nil {
		t.Fatal(err)
	}
	const want = `[{"unit":"owner","method":"GET","path":"/sample/owner","effect":"pure_read","auth_activity":"with_activity_hooks","mountable_in_mode":false}]`
	if out.String() != want+"\n" {
		t.Fatalf("dump = %s", out.String())
	}
	if _, err := reg.resolve(ModeReadOnly, []string{"owner"}); err == nil {
		t.Fatal("read-only selection admitted activity")
	}
	p.AuthActivity = apix.AuthActivityMode(99)
	if _, err := reg.resolve(ModeFull, []string{"owner"}); err == nil {
		t.Fatal("accepted unknown auth activity")
	}
}

func TestDumpRoutes(t *testing.T) {
	for _, key := range []string{"FIRESTORE_PROJECT", "FIRESTORE_EMULATOR_HOST", "APID_FIREBASE_JWKS_FILE"} {
		t.Setenv(key, "")
	}
	var builds int
	full := sample("write", ModeFull, apix.EffectMutation, &builds)
	cached := full.Declaration.Routes[0]
	cached.Pattern = "/cache"
	cached.Policy.Effect = apix.EffectReadWithCache
	pure := cached
	pure.Method = "POST"
	pure.Policy.Effect = apix.EffectPureRead
	full.Declaration.Routes = append(full.Declaration.Routes, pure, cached)
	reg := registry{full, sample("read", ModeReadOnly, apix.EffectPureRead, &builds)}
	const read = `{"unit":"read","method":"GET","path":"/sample/read","effect":"pure_read","auth_activity":"read_only","mountable_in_mode":true}`
	const blocked = `{"unit":"write","method":"GET","path":"/cache","effect":"read_with_cache","auth_activity":"read_only","mountable_in_mode":false},{"unit":"write","method":"GET","path":"/sample/write","effect":"mutation","auth_activity":"read_only","mountable_in_mode":false},{"unit":"write","method":"POST","path":"/cache","effect":"pure_read","auth_activity":"read_only","mountable_in_mode":false}`
	const all = `{"unit":"write","method":"GET","path":"/cache","effect":"read_with_cache","auth_activity":"read_only","mountable_in_mode":true},{"unit":"write","method":"GET","path":"/sample/write","effect":"mutation","auth_activity":"read_only","mountable_in_mode":true},{"unit":"write","method":"POST","path":"/cache","effect":"pure_read","auth_activity":"read_only","mountable_in_mode":true}`
	for _, tc := range []struct {
		reg  registry
		args []string
		want string
	}{
		{nil, []string{"--dump-routes"}, ""},
		{registry{sample("legacy", ModeFull, apix.EffectUnclassified, &builds)}, []string{"--dump-routes", "--mode=all"}, `{"unit":"legacy","method":"GET","path":"/sample/legacy","effect":"unclassified","auth_activity":"read_only","mountable_in_mode":true}`},
		{reg, []string{"--dump-routes"}, read + "," + blocked},
		{reg, []string{"--mode=read-only", "--allowlist=read,write", "--dump-routes"}, read + "," + blocked},
		{reg, []string{"--dump-routes", "--mode=all", "--allowlist=write"}, all},
		{reg, []string{"--dump-routes", "--allowlist=read"}, read},
	} {
		var out bytes.Buffer
		if err := run(t.Context(), tc.args, &out, tc.reg); err != nil || out.String() != "["+tc.want+"]\n" {
			t.Errorf("%v: %v output %q", tc.args, err, out.String())
		}
	}
	for _, arg := range []string{"--allowlist=read,read", "--allowlist=*", "--allowlist=unknown", "--allowlist=", "--listen=127.0.0.1:0", "--mode=other", "--dump-routes"} {
		var out bytes.Buffer
		if err := run(t.Context(), []string{"--dump-routes", arg}, &out, reg); err == nil || out.Len() != 0 {
			t.Errorf("accepted %s", arg)
		}
	}
	if builds != 0 {
		t.Fatalf("dump constructed %d units", builds)
	}
}

func TestCombinedInventory(t *testing.T) {
	reg := registeredUnits()
	var names []string
	effects := make(map[apix.Effect]int)
	for _, d := range reg {
		names = append(names, d.Declaration.Name)
		for _, r := range d.Declaration.Routes {
			effects[r.Policy.Effect]++
			if d.readOnly(r) != (r.Policy.AuthActivity == apix.AuthReadOnly && r.Policy.Effect != apix.EffectMutation) {
				t.Errorf("%s %s: unexpected read-only selection", r.Method, r.Pattern)
			}
		}
	}
	if len(effects) != 3 || effects[apix.EffectUnclassified] != 0 {
		t.Fatalf("effects %v", effects)
	}
	for _, mode := range []SelectionMode{ModeFull, ModeReadOnly} {
		var a, b bytes.Buffer
		if err := reg.dumpRoutes(&a, mode, nil, nil); err != nil {
			t.Fatal(err)
		}
		slices.Reverse(names)
		if err := reg.dumpRoutes(&b, mode, names, nil); err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(a.Bytes(), b.Bytes()) {
			t.Fatal("selection order changed inventory")
		}
		var rows []manifestRoute
		if err := json.Unmarshal(a.Bytes(), &rows); err != nil {
			t.Fatal(err)
		}
		seen := map[RouteKey]bool{}
		prev := ""
		count := 0
		for _, row := range rows {
			key := RouteKey{row.Method, row.Path}
			order := row.Unit + " " + row.Method + " " + row.Path
			if seen[key] || order <= prev || row.Mountable != (mode == ModeFull || row.Effect != "mutation" && row.AuthActivity == "read_only") ||
				row.PythonActivity == "" {
				t.Fatalf("invalid row: %+v", row)
			}
			seen[key] = true
			prev = order
			if row.Mountable {
				count++
			}
		}
		if mode == ModeReadOnly {
			checkRoutesFile(t, a.Bytes())
			checkUnitTable(t, rows)
		}
	}
}

// TestRegistrySorted keeps registeredUnits in unit-name order. Order has no meaning to
// serving (selection follows --allowlist; the dump sorts its rows), so a new unit sorts into place.
func TestRegistrySorted(t *testing.T) {
	var names []string
	for _, d := range registeredUnits() {
		names = append(names, d.Declaration.Name)
	}
	if !slices.IsSorted(names) {
		t.Fatalf("registeredUnits is not sorted by unit name: %v", names)
	}
}

// checkRoutesFile compares the read-only dump with routesFile, line by line.
func checkRoutesFile(t *testing.T, dump []byte) {
	t.Helper()
	var raw []json.RawMessage
	if err := json.Unmarshal(dump, &raw); err != nil {
		t.Fatal(err)
	}
	var got strings.Builder
	for _, row := range raw {
		got.Write(row)
		got.WriteByte('\n')
	}
	if *updateRoutes {
		if err := os.WriteFile(routesFile, []byte(got.String()), 0o644); err != nil {
			t.Fatal(err)
		}
		return
	}
	want, err := os.ReadFile(routesFile)
	if err != nil {
		t.Fatal(err)
	}
	if string(want) == got.String() {
		return
	}
	gotLines, wantLines := strings.Split(got.String(), "\n"), strings.Split(string(want), "\n")
	for _, line := range gotLines {
		if !slices.Contains(wantLines, line) {
			t.Errorf("registered, not in %s: %s", routesFile, line)
		}
	}
	for _, line := range wantLines {
		if !slices.Contains(gotLines, line) {
			t.Errorf("in %s, not registered: %s", routesFile, line)
		}
	}
	t.Fatalf("%s differs from the registry; rerun with: go test ./cmd/apid -run TestCombinedInventory -update", routesFile)
}

// checkUnitTable requires README.md's unit table to match the dump, one row per unit.
func checkUnitTable(t *testing.T, rows []manifestRoute) {
	t.Helper()
	var want []string
	for i := 0; i < len(rows); {
		unit := rows[i].Unit
		var n [5]int
		for ; i < len(rows) && rows[i].Unit == unit; i++ {
			r := rows[i]
			read := r.Effect == "pure_read" || r.Effect == "read_with_cache"
			n[0]++
			if read {
				n[1]++
				if r.Method == http.MethodGet {
					n[2]++
				}
			}
			if r.Mountable {
				n[3]++
				if r.Method == http.MethodGet {
					n[4]++
				}
			}
		}
		want = append(want, fmt.Sprintf("| %s | %d | %d | %d | %d | %d |", unit, n[0], n[1], n[2], n[3], n[4]))
	}
	readme, err := os.ReadFile("README.md")
	if err != nil {
		t.Fatal(err)
	}
	const header = "| Unit | Routes | Read handlers | Read GETs | Mountable reads | Mountable GETs |\n| --- | ---: | ---: | ---: | ---: | ---: |\n"
	_, table, found := strings.Cut(string(readme), header)
	table, _, _ = strings.Cut(table, "\n\n")
	if !found || table != strings.Join(want, "\n") {
		t.Fatalf("README.md unit table differs from the registry; want:\n%s", strings.Join(want, "\n"))
	}
}
