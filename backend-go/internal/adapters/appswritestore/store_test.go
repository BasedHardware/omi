package appswritestore

import (
	"os"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestConcurrentMembership(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	s := Store{UID: redistest.Unique(t, "uid"), Command: func(args ...string) (string, int64, error) {
		v, e := client.Do(t.Context(), args...)
		return v.Str, v.Int, e
	}}
	id := redistest.Unique(t, "app")
	for _, enable := range []bool{true, false} {
		var changed atomic.Int32
		var wg sync.WaitGroup
		for range 12 {
			wg.Go(func() {
				yes, e := s.Install(id, enable, true)
				if e != nil {
					t.Error(e)
				}
				if yes {
					changed.Add(1)
				}
			})
		}
		wg.Wait()
		if changed.Load() != 1 {
			t.Fatal(changed.Load())
		}
	}
	if raw, _, err := s.Command("GET", "plugins:"+id+":installs"); err != nil || raw != "0" {
		t.Fatal(raw, err)
	}
}

func TestVisibility(t *testing.T) {
	if visible(record{"private": true}, false) || !visible(record{"private": true}, true) || visible(record{"external_integration": record{"mcp_server_url": "url"}}, true) {
		t.Fatal("visibility")
	}
}
