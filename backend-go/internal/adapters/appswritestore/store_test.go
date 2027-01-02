package appswritestore

import (
	"errors"
	"maps"
	"os"
	"strconv"
	"strings"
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

// memTx is an in-memory Tx: enough for SaveReview's fenced lookup and review write.
type memTx map[string]record

func (m memTx) Get(path ...string) (record, error)    { return m[strings.Join(path, "/")], nil }
func (m memTx) Create(r record, path ...string) error { m[strings.Join(path, "/")] = r; return nil }
func (m memTx) Set(r record, path ...string) error    { m[strings.Join(path, "/")] = r; return nil }
func (m memTx) Update(r record, path ...string) error {
	maps.Copy(m[strings.Join(path, "/")], r)
	return nil
}
func (m memTx) Delete(path ...string) error { delete(m, strings.Join(path, "/")); return nil }

func reviewStore(t *testing.T, uid string, docs memTx) Store {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	return Store{UID: uid, Run: func(fn func(Tx) error) error { return fn(docs) },
		Command: func(args ...string) (string, int64, error) {
			v, e := client.Do(t.Context(), args...)
			return v.Str, v.Int, e
		},
		FindReviews: func(id string) (map[string]record, error) {
			all := map[string]record{}
			for path, doc := range docs {
				if reviewer, found := strings.CutPrefix(path, apps+"/"+id+"/reviews/"); found {
					all[reviewer] = doc
				}
			}
			return all, nil
		}}
}

func TestSaveReviewOnAMissingKeyStoresTheFullSet(t *testing.T) {
	id := redistest.Unique(t, "app")
	app := record{"id": id, "uid": "owner", "private": false}
	docs := memTx{apps + "/" + id: app, apps + "/" + id + "/reviews/other": {"score": 2.0, "uid": "other"}}
	s := reviewStore(t, redistest.Unique(t, "uid"), docs)

	if err := s.SaveReview(id, s.UID, app, record{"score": 4.0, "uid": s.UID}); err != nil {
		t.Fatal(err)
	}
	all, err := s.Reviews(id)
	if err != nil || len(all) != 2 || all["other"]["score"] != 2.0 || all[s.UID]["score"] != 4.0 {
		t.Fatal(all, err)
	}
	if _, ttl, err := s.Command("TTL", reviewKey(id)); err != nil || ttl <= 0 || ttl > 21600 {
		t.Fatal(ttl, err)
	}
}

func TestReviewsOnAMissingKeyReadFirestore(t *testing.T) {
	id := redistest.Unique(t, "app")
	docs := memTx{apps + "/" + id + "/reviews/other": {"score": 2.0, "uid": "other"}}
	s := reviewStore(t, redistest.Unique(t, "uid"), docs)

	all, err := s.Reviews(id)
	if err != nil || len(all) != 1 || all["other"]["score"] != 2.0 {
		t.Fatal(all, err)
	}
	if raw, _, err := s.Command("GET", reviewKey(id)); err != nil || raw == "" {
		t.Fatal("the Firestore snapshot was not cached", err)
	}
	empty := redistest.Unique(t, "app")
	if all, err := s.Reviews(empty); err != nil || len(all) != 0 {
		t.Fatal(all, err)
	}
	if raw, _, err := s.Command("GET", reviewKey(empty)); err != nil || raw != "{}" {
		t.Fatal(raw, err)
	}
}

func usernameStore(t *testing.T, uid string, owners map[string]string) Store {
	t.Helper()
	s := reviewStore(t, uid, memTx{})
	s.FindUsernameOwner = func(name string) (string, error) { return owners[name], nil }
	return s
}

// A persona of another account holds its name even when its Redis latch is missing.
func TestUsernameSkipsANameAnotherPersonaHolds(t *testing.T) {
	base := redistest.Unique(t, "alice")
	s := usernameStore(t, redistest.Unique(t, "uid"), map[string]string{base: "someone-else"})

	name, err := s.Username(base, true)
	if err != nil || name != base+"1" {
		t.Fatal(name, err)
	}
	if raw, _, err := s.Command("GET", "username:"+base+":uid"); err != nil || raw != "" {
		t.Fatal("the other account's name was latched to this uid", raw, err)
	}
	if name, err := s.Username(base, false); err != nil || name != "" {
		t.Fatal("an explicit taken name must claim nothing", name, err)
	}
}

func TestUsernameNeverOverwritesAnotherAccountsLatch(t *testing.T) {
	base := redistest.Unique(t, "bob")
	s := usernameStore(t, redistest.Unique(t, "uid"), nil)
	if _, _, err := s.Command("SET", "username:"+base+":uid", "other-uid"); err != nil {
		t.Fatal(err)
	}

	if name, err := s.Username(base, false); err != nil || name != "" {
		t.Fatal(name, err)
	}
	if raw, _, err := s.Command("GET", "username:"+base+":uid"); err != nil || raw != "other-uid" {
		t.Fatal(raw, err)
	}
	name, err := s.Username(base, true)
	if err != nil || name != base+"1" {
		t.Fatal(name, err)
	}
	if _, ttl, err := s.Command("TTL", "username:"+name+":uid"); err != nil || ttl <= 0 || ttl > 86400 {
		t.Fatal(ttl, err)
	}
}

// Every candidate is taken, by a persona doc or by another account's latch: the search ends.
func TestUsernameStopsAfterItsLastCandidate(t *testing.T) {
	for _, tc := range []struct {
		name  string
		owner string // the persona doc's owner, or "" when only latches hold the names
	}{{"persona docs", "someone-else"}, {"latches", ""}} {
		t.Run(tc.name, func(t *testing.T) {
			var asked []string
			claims := 0
			s := Store{UID: "me", FindUsernameOwner: func(name string) (string, error) {
				if len(asked) > usernameAttempts {
					return "", errors.New("the search did not stop")
				}
				asked = append(asked, name)
				return tc.owner, nil
			}, Command: func(...string) (string, int64, error) { claims++; return "", 0, nil }}
			name, err := s.Username("alice", true)
			if err != nil || name != "" {
				t.Fatalf("name = %q, %v", name, err)
			}
			if len(asked) != 100 || asked[0] != "alice" || asked[99] != "alice99" {
				t.Fatalf("asked for %d names: %v", len(asked), asked)
			}
			if want := map[bool]int{true: 100, false: 0}[tc.owner == ""]; claims != want {
				t.Fatalf("%d claims, want %d", claims, want)
			}
		})
	}
}

func TestUsernameCanTakeItsLastCandidate(t *testing.T) {
	base := redistest.Unique(t, "carol")
	owners := map[string]string{base: "someone-else"}
	for i := 1; i < usernameAttempts-1; i++ {
		owners[base+strconv.Itoa(i)] = "someone-else"
	}
	s := usernameStore(t, redistest.Unique(t, "uid"), owners)
	if name, err := s.Username(base, true); err != nil || name != base+"99" {
		t.Fatal(name, err)
	}
}

// An account wipe's fence stops a rebuild from caching a snapshot read before the wipe.
func TestReviewsDoNotRefillDuringAWipeFence(t *testing.T) {
	id := redistest.Unique(t, "app")
	docs := memTx{apps + "/" + id + "/reviews/wiped": {"score": 2.0, "uid": "wiped"}}
	s := reviewStore(t, redistest.Unique(t, "uid"), docs)
	if _, _, err := s.Command("SET", reviewKey(id)+":erasing", "1", "EX", "600"); err != nil {
		t.Fatal(err)
	}

	if _, err := s.Reviews(id); err != nil {
		t.Fatal(err)
	}
	if raw, _, err := s.Command("GET", reviewKey(id)); err != nil || raw != "" {
		t.Fatal("a fenced rebuild was cached", raw, err)
	}
}

func TestDelayedReviewFillAfterWipeFenceExpires(t *testing.T) {
	id := redistest.Unique(t, "app")
	key := reviewKey(id)
	path := apps + "/" + id + "/reviews/"
	docs := memTx{path + "wiped": {"score": 2.0}, path + "other": {"score": 5.0}}
	s := reviewStore(t, redistest.Unique(t, "uid"), docs)
	find := s.FindReviews
	s.FindReviews = func(id string) (map[string]record, error) {
		snapshot, err := find(id)
		s.FindReviews = find
		for _, args := range [][]string{
			{"SADD", key + ":erased", "wiped"},
			{"SET", key + ":erasing", "1", "EX", "600"},
			// Real Redis has no fake clock. Move the deadline into the past.
			{"EXPIRE", key + ":erasing", "-1"},
		} {
			if _, _, cmdErr := s.Command(args...); cmdErr != nil {
				t.Fatal(cmdErr)
			}
		}
		delete(docs, path+"wiped")
		return snapshot, err
	}
	if _, err := s.Reviews(id); err != nil {
		t.Fatal(err)
	}
	if raw, _, err := s.Command("GET", key); err != nil || raw != "" {
		t.Fatal("cached a pre-wipe snapshot", raw, err)
	}
	if all, err := s.Reviews(id); err != nil || len(all) != 1 || all["other"] == nil {
		t.Fatal(all, err)
	}
	if raw, _, err := s.Command("GET", key); err != nil || !strings.Contains(raw, "other") {
		t.Fatal("clean snapshot not cached", raw, err)
	}
}
