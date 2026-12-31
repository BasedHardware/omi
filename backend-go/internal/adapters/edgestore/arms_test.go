package edgestore

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestExperimentClaim(t *testing.T) {
	r := newFlagRig(t, nil, "")
	r.setVersion(1)
	r.setRule("a-b", map[string]any{"active": true, "rollout_percentage": 100, "payload": `{"experiment":{"audience":{"min_build":{"ios":7}}}}`})
	ref := r.bench.Raw.Doc("users/owner")
	if _, err := ref.Set(t.Context(), map[string]any{"keep": true}); err != nil {
		t.Fatal(err)
	}
	handle := edge.ExperimentUnit(r.flags, Arms{Docs: r.bench.Store}, r.clock).Routes[0].Handle
	check := func(uid, want string, build ...string) {
		t.Helper()
		in := apix.Input{Body: []byte(`{"keys":["a-b","a-b"]}`), HeaderValues: func(k string) []string {
			if k == "X-App-Platform" {
				return []string{"ios"}
			}
			return build
		}}
		out, err := handle(t.Context(), apitest.CallForTest(t, uid), in)
		got, e := json.Marshal(out.Body)
		if err != nil || e != nil || string(got) != want {
			t.Fatalf("%s %v %v", got, err, e)
		}
	}
	const empty = `{"assignments":[]}`
	check("owner", empty, "7", "8")
	before, err := ref.Get(t.Context())
	if err != nil || before.Data()["flag_experiments"] != nil {
		t.Fatal("duplicate build admitted")
	}
	check("owner", empty, "7")
	after, err := ref.Get(t.Context())
	if err != nil || after.Data()["keep"] != true {
		t.Fatal("lost profile")
	}
	arm, err := after.DataAt("flag_experiments.a-b.arm")
	name, ok := arm.(string)
	if err != nil || !ok {
		t.Fatalf("arm %v: %v", arm, err)
	}
	if _, err = ref.Set(t.Context(), map[string]any{"flag_experiments": map[string]any{"a-b": map[string]any{"arm": arm, "exposed_at": r.clock.Now()}}}); err != nil {
		t.Fatal(err)
	}
	check("owner", `{"assignments":[{"key":"a-b","arm":"`+name+`","payload_json":null}]}`)
	check("other", empty, "7")
}
