package devtailstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestActionReplayGeneration(t *testing.T) {
	f := openFixture(t)
	f.key = "stable"
	const body = `{"description":"same task"}`
	const state = "task_intelligence_control/state"
	f.seed(t, state, doc{"account_generation": 7})
	first := f.request(t, create, actions, body, 200)
	f.seed(t, state, doc{"account_generation": 8})
	next := f.request(t, create, actions, body, 200)
	if first["id"] == next["id"] {
		t.Fatal("replayed a retired action item")
	}
	if retry := f.request(t, create, actions, body, 200); retry["id"] != next["id"] {
		t.Fatal("did not replay the current action item")
	}
	path := "action_items/" + text(next["id"])
	row := f.get(t, "users/"+owner+"/"+path)
	row["account_generation"] = int64(7)
	f.seed(t, path, row)
	f.request(t, create, actions, body, 409)
}

func TestUnkeyedCreateAfterAbandonedEffects(t *testing.T) {
	f := openFixture(t)
	const body = `{"description":"again","due_at":"` + due + `"}`
	f.effectErr = errors.New("schedule unavailable")
	f.request(t, create, actions, body, 500)
	f.effectErr = nil
	id := f.reminders[0].ID
	f.request(t, remove, actions+"/"+id, "", 200)
	f.s.Clock = clock.Fixed{T: f.s.Clock.Now().Add(5 * time.Minute)}
	if got := f.request(t, create, actions, body, 200); got["id"] == id {
		t.Fatal("reused abandoned create")
	}
}
