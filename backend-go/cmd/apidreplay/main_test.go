package apidreplay

import (
	"maps"
	"os"
	"slices"
	"strconv"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestMain(m *testing.M) {
	if err := docstoretest.TakeHost(); err != nil {
		panic(err)
	}
	m.Run()
}

// replayDatabases holds the Redis databases that no case is using. Every package shares
// database 0.
var replayDatabases = func() chan string {
	free := make(chan string, 13)
	for number := range cap(free) {
		free <- strconv.Itoa(3 + number)
	}
	return free
}()

// leaseRedis gives a case an empty Redis database that nothing else uses until the case ends.
// Cases run in parallel, and many keep the recorded owner or touch keys that name no owner.
func leaseRedis(t *testing.T) *redisx.Client {
	t.Helper()
	database := <-replayDatabases
	t.Cleanup(func() { replayDatabases <- database }) // Runs last, after the case's own cleanup.
	rdb := redistest.OpenDatabase(t, os.Getenv, database)
	if _, err := rdb.Do(t.Context(), "FLUSHDB"); err != nil {
		t.Fatal(err)
	}
	return rdb
}

// replayScore counts the cases that passed for each route.
type replayScore struct {
	mu     sync.Mutex
	routes map[string][2]int
}

func (s *replayScore) add(route string, passed bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	n := s.routes[route]
	n[1]++
	if passed {
		n[0]++
	}
	s.routes[route] = n
}

func (s *replayScore) log(t *testing.T) {
	t.Helper()
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, route := range slices.Sorted(maps.Keys(s.routes)) {
		t.Logf("W1-PARITY %s %d/%d", route, s.routes[route][0], s.routes[route][1])
	}
}
