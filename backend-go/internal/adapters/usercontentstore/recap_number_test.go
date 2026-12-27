package usercontentstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRecapWholeDoublesReadAsIntegers(t *testing.T) {
	stats, ok := ownerRecap.stats(record{"watching_minutes": 30.0})
	if !ok || stats["watching_minutes"] != int64(30) {
		t.Fatalf("stats = %v, %v", stats, ok)
	}
	if _, valid := ownerRecap.stats(record{"watching_minutes": 30.5}); valid {
		t.Fatal("accepted a fraction")
	}
	rows, ok := ownerRecap.projectList([]any{record{"latitude": 2.0, "duration_seconds": 3.0}}, []string{"latitude", "duration_seconds"})
	if !ok || rows[0]["latitude"] != apix.Float(2) || rows[0]["duration_seconds"] != int64(3) {
		t.Fatalf("rows = %v, %v", rows, ok)
	}
}
