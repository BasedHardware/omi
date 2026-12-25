package homemode

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"
)

// configOracle is Python's own admission functions, recorded by test_record_homemode_config.
type configOracle struct {
	Fence []struct {
		Raw   string  `json:"raw"`
		Fence *string `json:"fence"` // UTC isoformat, or null for no fence
	} `json:"fence"`
	V3 []struct {
		Env     map[string]string          `json:"env"`
		Seen    bool                       `json:"seen"`
		Capable bool                       `json:"capable"`
		Members map[string]map[string]bool `json:"members"` // null: membership unknown
		Then    struct {
			V3   bool `json:"v3"`
			Held bool `json:"held"`
		} `json:"then"`
	} `json:"v3"`
	Index []struct {
		Env  map[string]string `json:"env"`
		Seen bool              `json:"seen"`
		Then bool              `json:"then"`
	} `json:"index"`
}

func loadConfigOracle(t *testing.T) configOracle {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle_config.json")
	if err != nil {
		t.Fatal(err)
	}
	var o configOracle
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&o); err != nil {
		t.Fatal(err)
	}
	if len(o.Fence) == 0 || len(o.V3) == 0 || len(o.Index) == 0 {
		t.Fatal("empty config oracle")
	}
	return o
}

func newOwner(env func(string) (string, bool), rd reads) *owner {
	return &owner{id: "owner-1", now: oracleNow, env: env, rd: rd, c: newCaches(10, 10, 10), f: &Facts{}}
}

// TestFenceMatchesPython: writer_fence on Python 3.11 for each recorded value.
func TestFenceMatchesPython(t *testing.T) {
	for _, c := range loadConfigOracle(t).Fence {
		got, ok := writerFence(c.Raw)
		if ok != (c.Fence != nil) {
			t.Errorf("writerFence(%q) parsed %t (%v), python %v", c.Raw, ok, got, deref(c.Fence))
			continue
		}
		if !ok {
			continue
		}
		want, err := time.Parse(time.RFC3339Nano, *c.Fence)
		if err != nil {
			t.Fatal(err)
		}
		if !got.Equal(want) {
			t.Errorf("writerFence(%q) = %v, python %v", c.Raw, got.UTC(), want)
		}
	}
}

// TestV3AdmissionMatchesPython: conversations_v3_enabled and v3_intake_held_out, including an
// empty versus unset CONVERSATIONS_V3_STAGE and OMI_ENV_STAGE.
func TestV3AdmissionMatchesPython(t *testing.T) {
	for i, c := range loadConfigOracle(t).V3 {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			o := newOwner(lookup(c.Env), reads{
				exists: func(key string) (bool, error) {
					return (key == "episodes:client_seen:owner-1" && c.Seen) ||
						(key == "conversations_v3:client_capable:owner-1" && c.Capable), nil
				},
				cohorts: func() (map[string]any, bool, error) {
					if c.Members == nil {
						return nil, false, errors.New("unavailable")
					}
					envs := map[string]any{}
					for env, flags := range c.Members {
						inner := map[string]any{}
						for k, v := range flags {
							inner[k] = v
						}
						envs[env] = inner
					}
					return map[string]any{"cohorts": envs}, true, nil
				},
			})
			if got := o.v3Enabled(); got != c.Then.V3 {
				t.Errorf("v3 %t, python %t (%+v)", got, c.Then.V3, c)
			}
			if got := o.heldOut(); got != c.Then.Held {
				t.Errorf("held %t, python %t (%+v)", got, c.Then.Held, c)
			}
		})
	}
}

// TestIndexAdmissionMatchesPython: home_visibility_index.enabled, including the percent parse.
func TestIndexAdmissionMatchesPython(t *testing.T) {
	for i, c := range loadConfigOracle(t).Index {
		o := newOwner(lookup(c.Env), reads{exists: func(key string) (bool, error) {
			return key == "episodes:client_seen:owner-1" && c.Seen, nil
		}})
		if got := o.indexEnabled(); got != c.Then {
			t.Errorf("case %d %v seen=%t: indexed %t, python %t", i, c.Env, c.Seen, got, c.Then)
		}
	}
}
