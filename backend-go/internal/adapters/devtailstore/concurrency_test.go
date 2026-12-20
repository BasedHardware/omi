package devtailstore

import (
	"net/http"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestMemoryBurst(t *testing.T) {
	f := openFixture(t)
	f.memoryKey(t)
	key := "rl:dev:memories_write_burst:" + f.principal.RateKey
	if _, err := f.s.Redis.Do(t.Context(), "SET", key, "30", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	f.request(t, create, memories, `{"content":"refused"}`, 429)
	if f.captured != 0 {
		t.Fatal("capture ran after refusal")
	}
	f.request(t, create, memories+"/batch", `{"memories":[]}`, 200)
	f.request(t, http.MethodGet, memories+"/search?query=x", "", 200)
}

func TestConcurrentProgress(t *testing.T) {
	f := openFixture(t)
	goal := f.request(t, create, goalPath, `{"title":"Count","target_value":10}`, 200)
	id := text(goal["id"])
	var group sync.WaitGroup
	for i := range 4 {
		call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: f.principal})
		group.Go(func() {
			_, err := f.s.Change(t.Context(), call, devtail.Change{Resource: "goals", ID: id, Method: http.MethodPatch, Progress: true, Rows: []doc{{"current_value": float64(i)}}})
			if err != nil {
				t.Error(err)
			}
		})
	}
	group.Wait()
	if f.get(t, "users/"+owner+"/goals/"+id)["latest_progress_sequence"] != int64(4) {
		t.Fatal("lost progress event")
	}
}
