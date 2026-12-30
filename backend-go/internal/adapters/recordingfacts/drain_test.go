package recordingfacts

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestOnlyOwnerFacts(t *testing.T) {
	d := Drain{}
	for _, name := range []string{"recording_facts/id", "users/u/recording_facts/id/more/child", "users/u/unrelated/id"} {
		if err := d.apply(t.Context(), docstore.ScanRow{Path: name, UpdateTime: time.Now()}); !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("accepted foreign path %v", err)
		}
	}
}
