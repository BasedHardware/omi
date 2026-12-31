package edgestore

import (
	"context"
	"encoding/json"
	"strconv"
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

func TestExperimentLegacyOwner(t *testing.T) {
	r := newFlagRig(t, nil, "")
	r.setVersion(1)
	r.setRule("legacy", map[string]any{"active": true, "rollout_percentage": 100, "payload": `{"experiment":{"audience":{"owner":true,"wore_within_days":1,"first_connection_within_days":7}}}`})
	handle := edge.ExperimentUnit(r.flags, Arms{Docs: r.bench.Store}, r.clock).Routes[0].Handle
	for _, tc := range []struct {
		uid                      string
		proof, old, hidden, want bool
	}{
		{"unproven", false, false, false, false}, {"relayed", true, false, false, true}, {"old", true, true, false, false}, {"hidden", true, false, true, false},
	} {
		t.Run(tc.uid, func(t *testing.T) {
			ref := r.bench.Raw.Doc("users/" + tc.uid)
			put := func(path string, data map[string]any) {
				t.Helper()
				if _, err := r.bench.Raw.Doc("users/"+tc.uid+path).Set(t.Context(), data); err != nil {
					t.Fatal(err)
				}
			}
			put("", map[string]any{"keep": true})
			put("/conversations/card", map[string]any{"source": "friend", "created_at": r.clock.Now(), "recording_pieces": []any{map[string]any{"recording_id": "audio"}}, "pre_pairing_quarantined": tc.hidden})
			if tc.proof {
				put("/conversations/audio", map[string]any{"source": "omi", "client_platform": "ios"})
			}
			if tc.old {
				put("/conversations/old", map[string]any{"source": "omi", "client_platform": "android", "created_at": r.clock.Now().AddDate(0, 0, -8)})
			}
			_, err := handle(t.Context(), apitest.CallForTest(t, tc.uid), apix.Input{Body: []byte(`{"keys":["legacy"]}`), HeaderValues: func(string) []string { return nil }})
			if err != nil {
				t.Fatal(err)
			}
			got, err := ref.Get(t.Context())
			if err != nil || (got.Data()["flag_experiments"] != nil) != tc.want {
				t.Fatalf("claim = %v, %v", got, err)
			}
		})
	}
}

func TestExposureAcceptance(t *testing.T) {
	for _, refuseFirst := range []bool{false, true} {
		t.Run(strconv.FormatBool(refuseFirst), func(t *testing.T) {
			r := newFlagRig(t, nil, "")
			r.setVersion(1)
			r.setRule("trial", map[string]any{"active": true, "rollout_percentage": 100, "payload": `{"experiment":{}}`})
			ref := r.bench.Raw.Doc("users/owner")
			if _, err := ref.Set(t.Context(), map[string]any{"keep": true}); err != nil {
				t.Fatal(err)
			}
			calls := 0
			var arm string
			send := func(_ context.Context, uid, key string, record map[string]any) bool {
				calls++
				name, valid := record["arm"].(string)
				if !valid || uid != "owner" || key != "trial" || name == "" || (arm != "" && arm != name) {
					t.Fatal("invalid exposure")
				}
				arm = name
				return !refuseFirst || calls > 1
			}
			handle := edge.ExperimentUnit(r.flags, Arms{Docs: r.bench.Store, Expose: send}, r.clock).Routes[0].Handle
			check := func(served bool) {
				t.Helper()
				out, err := handle(t.Context(), apitest.CallForTest(t, "owner"), apix.Input{Body: []byte(`{"keys":["trial"]}`), HeaderValues: func(string) []string { return nil }})
				got, e := json.Marshal(out.Body)
				want := `{"assignments":[]}`
				if served {
					want = `{"assignments":[{"key":"trial","arm":"` + arm + `","payload_json":null}]}`
				}
				if err != nil || e != nil || string(got) != want {
					t.Fatal(string(got), err, e)
				}
				snap, err := ref.Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				value, err := snap.DataAt("flag_experiments.trial")
				record, ok := value.(map[string]any)
				if err != nil || !ok || record["arm"] != arm || (record["exposed_at"] != nil) != served || record["assigned_at"] == nil || snap.Data()["keep"] != true {
					t.Fatal("incorrect persisted claim", value, err)
				}
			}
			wantCalls := 1
			if refuseFirst {
				check(false)
				wantCalls++
			}
			check(true)
			check(true)
			if calls != wantCalls {
				t.Fatal("exposures", calls)
			}
		})
	}
}
