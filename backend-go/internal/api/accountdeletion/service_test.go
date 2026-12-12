package accountdeletion

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestInventory(t *testing.T) {
	want, err := os.ReadFile("testdata/python_inventory.txt")
	if err != nil {
		t.Fatal(err)
	}
	var got strings.Builder
	for _, target := range Inventory() {
		got.WriteString(target.Kind + " " + target.Name + "\n")
	}
	if got.String() != string(want) {
		t.Fatal("review inventory against Python erasure and portability sources")
	}
}

type source struct{ snap Snapshot }

func (s source) Snapshot(context.Context, apix.Call) (Snapshot, error)   { return s.snap, nil }
func (source) Pixels(context.Context, apix.Call, string) ([]byte, error) { return []byte("pixel"), nil }

func TestExport(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	want, err := os.ReadFile("testdata/export.json")
	if err != nil {
		t.Fatal(err)
	}
	src := source{Snapshot{Plugins: Record{}, Rows: map[string][]Record{}}}
	data, err := Export(ctx, c, src, false)
	if err != nil {
		t.Fatal(err)
	}
	var pretty bytes.Buffer
	if err = json.Indent(&pretty, data, "", "  "); err != nil || !bytes.Equal(pretty.Bytes(), bytes.TrimSpace(want)) {
		t.Fatalf("export %s: %v", data, err)
	}
	frame := Record{"state": "uploaded"}
	src.snap.Rows["frame_requests"] = []Record{frame}
	if data, err = Export(ctx, c, src, true); err == nil || data != nil {
		t.Fatal("missing image accepted")
	}
	frame["storage_id"] = "stored"
	data, err = Export(ctx, c, src, true)
	if err != nil || !bytes.Contains(data, []byte("cGl4ZWw=")) || !bytes.HasSuffix(data, []byte(`"export_complete": true}`)) {
		t.Fatalf("stream %s: %v", data, err)
	}
}
