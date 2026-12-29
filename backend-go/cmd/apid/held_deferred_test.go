package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestHeldDeferredPages(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "dev")
	bench := docstoretest.Open(t)
	data, err := os.ReadFile("testdata/held/deferred.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name    string   `json:"name"`
		Limit   int      `json:"limit"`
		Marked  int      `json:"marked"`
		Ages    []any    `json:"ages"`
		IDs     []string `json:"ids"`
		Next    any      `json:"next"`
		Skipped float64  `json:"skipped"`
		Capped  float64  `json:"capped"`
	}
	if err = json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			b := &batch{docs: bench.Store, metrics: prometheus.NewRegistry()}
			unit, err := b.heldManifest()
			if err != nil {
				t.Fatal(err)
			}
			h := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
			owner := "held-page-" + tc.Name
			now := float64(time.Now().Unix())
			for i := range tc.Marked + len(tc.Ages) {
				id := fmt.Sprintf("%03d", i)
				job := map[string]any{
					"owner_id": owner, "owner_key": fmt.Sprintf("%x", sha256.Sum256([]byte(owner))),
					"state": "allowance_held", "capture_at": 100.0, "segment_id": id,
				}
				var age any = 0.0
				if i >= tc.Marked {
					age = tc.Ages[i-tc.Marked]
				}
				switch v := age.(type) {
				case float64:
					job["local_replay_refused_at"] = now - v
				case nil:
				default:
					if v == "foreign" {
						job["owner_id"] = "other"
					}
					job["local_replay_refused_at"] = v
				}
				if _, err = bench.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(t.Context(), job); err != nil {
					t.Fatal(err)
				}
			}
			var ids []string
			var next any
			url := fmt.Sprintf("%s?limit=%d", synchttp.HeldPath, tc.Limit)
			for range 20 {
				req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, url, nil)
				req.Header.Set("Authorization", apitest.Bearer(owner))
				w := httptest.NewRecorder()
				h.ServeHTTP(w, req)
				var page struct {
					Units []struct {
						ID string `json:"segment_id"`
					} `json:"units"`
					Next any `json:"next_cursor"`
				}
				if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &page) != nil || page.Units == nil {
					t.Fatal(w.Code, w.Body.String())
				}

				for _, row := range page.Units {
					ids = append(ids, row.ID)
				}
				next = page.Next
				// The phone stops even with a cursor if the list is empty.
				if tc.Name != "phone" || len(page.Units) == 0 || next == nil {
					break
				}
				url = fmt.Sprintf("%s?limit=%d&cursor=%s", synchttp.HeldPath, tc.Limit, next)
			}
			if !slices.Equal(ids, tc.IDs) || next != tc.Next {
				t.Fatal(ids, next)
			}
			metrics, err := b.metrics.Gather()
			if err != nil {
				t.Fatal(err)
			}
			want := map[string]float64{"omi_held_replay_scan_limit_total": tc.Capped, "omi_held_replay_deferred_units_total": tc.Skipped}
			for _, family := range metrics {
				if family.GetName() == "omi_held_replay_deferred_oldest_age_seconds" && family.Metric[0].GetGauge().GetValue() < now-100 {
					t.Error(family)
				}
				if n, ok := want[family.GetName()]; ok {
					if family.Metric[0].GetCounter().GetValue() != n {
						t.Error(family)
					}
					delete(want, family.GetName())
				}
			}
			if len(want) != 0 {
				t.Fatal(want)
			}
		})
	}
}
