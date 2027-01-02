package listenbatch

import (
	"context"
	"errors"
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

var errUnreadable = errors.New("authority cannot be read")

// verdict is one answer of the deletion check. A slow one spends its whole budget first.
type verdict struct {
	deleted bool
	err     error
	slow    bool
}

// answers serves the verdicts in order and repeats the last one.
func answers(svc *Service, verdicts ...verdict) *int {
	calls := new(int)
	svc.CheckCommitted = func(ctx context.Context, _, _ string) (bool, error) {
		v := verdicts[min(*calls, len(verdicts)-1)]
		*calls++
		if v.slow {
			<-ctx.Done()
		}
		return v.deleted, v.err
	}
	return calls
}

// Both deletions, and how each ends the socket.
var deletions = []struct {
	name string
	verdict
	want error
	code uint16
}{
	{"account", verdict{err: docstore.ErrOwnerDeleting}, listen.ErrOwnerDeleting, 4005},
	{"conversation", verdict{deleted: true}, listen.ErrBatchFenced, 1008},
}

// The socket ends with the failed pack, so it must erase its own upload before that.
func TestSocketErasesUploadRacedByDeletion(t *testing.T) {
	unreadable := verdict{err: errUnreadable}
	for _, d := range deletions {
		slow := d.verdict
		slow.slow = true
		for _, tc := range []struct {
			name             string
			verdicts         []verdict
			refuse           int  // deletes that fail before one is taken
			purged           bool // a purge removes the object just before the delete
			checks, attempts int
		}{
			{"check blip", []verdict{unreadable, d.verdict}, 0, false, 2, 1},
			{"delete blips", []verdict{d.verdict}, 2, false, 1, 3},
			{"both blip", []verdict{unreadable, d.verdict}, 1, false, 2, 2},
			{"slow check", []verdict{slow}, 0, false, 1, 1},
			{"purged first", []verdict{d.verdict}, 0, true, 1, 1},
		} {
			t.Run(d.name+"/"+tc.name, func(t *testing.T) {
				m := newMobile(t)
				checks := answers(&m.svc, tc.verdicts...)
				attempts := 0
				m.bucket.onDelete = func(w http.ResponseWriter, name string) bool {
					attempts++
					switch {
					case attempts <= tc.refuse:
						w.WriteHeader(http.StatusServiceUnavailable)
					case tc.purged:
						delete(m.bucket.objects, name)
						w.WriteHeader(http.StatusNotFound)
					default:
						return false
					}
					return true
				}
				s := runMobile(t, m.prepare(t))
				m.bucket.mu.Lock()
				defer m.bucket.mu.Unlock()
				if m.bucket.creates != 1 || len(m.bucket.objects) != 0 {
					t.Fatalf("creates %d, objects left %d", m.bucket.creates, len(m.bucket.objects))
				}
				if *checks != tc.checks || attempts != tc.attempts {
					t.Fatalf("%d checks and %d deletes, want %d and %d", *checks, attempts, tc.checks, tc.attempts)
				}
				if s.side.Code != d.code || len(s.sent) != 3 || len(m.projection) != 0 {
					t.Fatalf("close %v after %d messages, want %d and no receipt", s.side, len(s.sent), d.code)
				}
			})
		}
	}
}

// One blip alone must not cost a live recording its pack.
func TestSocketKeepsUploadAfterCheckBlip(t *testing.T) {
	m := newMobile(t)
	answers(&m.svc, verdict{err: errUnreadable}, verdict{})
	if s := runMobile(t, m.prepare(t)); s.side.Code != 1000 || len(s.sent) != 4 || len(m.bucket.objects) != 2 {
		t.Fatalf("close %v, %d messages, %d objects", s.side, len(s.sent), len(m.bucket.objects))
	}
}

func TestCreateBoundsItsRetries(t *testing.T) {
	create := func(t *testing.T, m *mobile, want error) {
		t.Helper()
		a, ok := m.prepare(t).Sink.(*archive)
		if !ok {
			t.Fatal("missing archive")
		}
		if _, err := a.create(t.Context(), "private", "raw-live/pack", []byte("audio"), row{}, false); !errors.Is(err, want) {
			t.Fatalf("create() = %v, want %v", err, want)
		}
	}
	setup := func(t *testing.T, code int, verdicts ...verdict) (m mobile, checks, deletes *int) {
		t.Helper()
		m, deletes = newMobile(t), new(int)
		checks = answers(&m.svc, verdicts...)
		m.bucket.onDelete = func(w http.ResponseWriter, name string) bool {
			*deletes++
			if code == http.StatusNotFound {
				delete(m.bucket.objects, name)
			}
			w.WriteHeader(code)
			return true
		}
		return m, checks, deletes
	}
	for _, d := range deletions {
		t.Run(d.name+"/purged first", func(t *testing.T) {
			m, checks, deletes := setup(t, http.StatusNotFound, d.verdict)
			create(t, &m, d.want)
			if *checks != 1 || *deletes != 1 || len(m.bucket.objects) != 0 {
				t.Fatalf("%d checks, %d deletes, %d objects", *checks, *deletes, len(m.bucket.objects))
			}
		})
		t.Run(d.name+"/delete outage", func(t *testing.T) {
			m, checks, deletes := setup(t, http.StatusServiceUnavailable, d.verdict)
			create(t, &m, errCustody)
			if *checks != 1 || *deletes != 3 || len(m.bucket.objects) != 1 {
				t.Fatalf("%d checks, %d deletes, %d objects", *checks, *deletes, len(m.bucket.objects))
			}
		})
		t.Run(d.name+"/earlier generation", func(t *testing.T) {
			m, _, deletes := setup(t, http.StatusServiceUnavailable, verdict{}, d.verdict)
			create(t, &m, nil)
			create(t, &m, d.want)
			if *deletes != 0 || len(m.bucket.objects) != 1 {
				t.Fatalf("%d deletes, %d objects", *deletes, len(m.bucket.objects))
			}
		})
	}
	t.Run("unreadable authority", func(t *testing.T) {
		m, checks, deletes := setup(t, http.StatusServiceUnavailable, verdict{err: errUnreadable})
		create(t, &m, errUnreadable)
		if *checks != 2 || *deletes != 0 || len(m.bucket.objects) != 1 {
			t.Fatalf("%d checks, %d deletes, %d objects", *checks, *deletes, len(m.bucket.objects))
		}
	})
}
