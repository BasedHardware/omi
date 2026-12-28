package searchtoolsstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestAbsentAndBlankIcon(t *testing.T) {
	r := docstore.ScanRow{Path: "folders/f", Fields: fields{"name": "abc"}}
	if folder(r)["icon"] != "📁" {
		t.Fatal("missing icon")
	}
	r.Fields["icon"] = nil
	if folder(r)["icon"] != "folder" {
		t.Fatal("null icon")
	}
}
