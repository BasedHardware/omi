package apidreplay

import (
	"encoding/json"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userdatawritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestMemoryImportsPython(t *testing.T) {
	dir := unpackCases(t, "memory-imports")
	replay(t, dir, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		reg := prometheus.NewRegistry()
		metrics, err := userdatawritestore.NewImportMetrics(reg)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { checkImportEvents(t, dir, reg) })
		return userdatawrite.ImportUnit(userdatawritestore.Store{Docs: e.Docs, Clock: e.Clock, StoreFullBody: e.Variables["MEMORY_IMPORT_BODY_STORAGE_MODE"] == "full", ImportMetrics: metrics})
	})
}

func checkImportEvents(t *testing.T, dir string, reg *prometheus.Registry) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(dir, filepath.Base(t.Name())+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var c struct {
		Then struct {
			Events map[string]int `json:"memory_events"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]int{}
	for _, family := range families {
		for _, metric := range family.GetMetric() {
			var labels []string
			for _, label := range metric.GetLabel() {
				labels = append(labels, label.GetName()+"="+label.GetValue())
			}
			slices.Sort(labels)
			got[family.GetName()+":"+strings.Join(labels, ",")] = int(metric.GetCounter().GetValue())
		}
	}
	if !maps.Equal(got, c.Then.Events) {
		t.Errorf("product events %v, Python %v", got, c.Then.Events)
	}
}
