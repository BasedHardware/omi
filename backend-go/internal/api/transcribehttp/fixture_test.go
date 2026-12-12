package transcribehttp

import (
	"context"
	"errors"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/transcribehttpstore/storetest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The emulator bench exposes Raw for fixtures. Keep SDK types inferred here
// and implement the three transaction operations using one real transaction.
type snapshot interface {
	Exists() bool
	Data() map[string]any
	DataTo(any) error
}
type transaction[R any, S snapshot, O any] interface {
	GetAll([]R) ([]S, error)
	Set(R, any, ...O) error
}
type emulatorTx struct {
	read    func(string) (snapshot, error)
	pending map[string]object
}

func (tx emulatorTx) Get(path string, dst any) (bool, error) {
	s, err := tx.read(path)
	if err != nil || !s.Exists() {
		return false, err
	}
	return true, s.DataTo(dst)
}

func (tx emulatorTx) Update(path string, data object) error {
	s, err := tx.read(path)
	if err != nil {
		return err
	}
	if !s.Exists() {
		return errors.New("missing document")
	}
	row := s.Data()
	maps.Copy(row, data)
	tx.pending[path] = row
	return nil
}

func (tx emulatorTx) IncrementCounters(path string, deltas object) error {
	s, err := tx.read(path)
	if err != nil {
		return err
	}
	row := s.Data()
	if row == nil {
		row = object{}
	}
	for key, value := range deltas {
		n, ok := value.(int64)
		if !ok {
			return errors.New("bad increment")
		}
		if previous, ok := row[key].(int64); ok {
			n += previous
		}
		row[key] = n
	}
	tx.pending[path] = row
	return nil
}

func runTx[R any, S snapshot, O, Opt any, T transaction[R, S, O]](ctx context.Context, c apix.Call,
	doc func(string) R, run func(context.Context, func(context.Context, T) error, ...Opt) error, fn func(storetest.Tx) error) error {
	return run(ctx, func(_ context.Context, raw T) error {
		tx := emulatorTx{pending: map[string]object{}, read: func(path string) (snapshot, error) {
			ss, err := raw.GetAll([]R{doc(path)})
			if err != nil {
				return nil, err
			}
			return ss[0], nil
		}}
		marker, err := tx.read("account_deletions/" + c.Tenant())
		if err != nil {
			return err
		}
		if marker.Exists() {
			return errors.New("deletion in progress")
		}
		if err = fn(tx); err != nil {
			return err
		}
		for path, row := range tx.pending {
			if err = raw.Set(doc(path), row); err != nil {
				return err
			}
		}
		return c.Err()
	})
}

type media struct {
	exists, empty, down              bool
	paths, deleted                   []string
	signed                           int
	uploadPath, uploaded             string
	uploadErr, decodeErr, extractErr error
	rate                             int
	seconds, duration                float64
}

func (m *media) Exists(_ context.Context, c apix.Call, path string) (bool, error) {
	if path != mainPath(c) {
		return false, errors.New("unexpected path")
	}
	return m.exists, nil
}

func (m *media) List(_ context.Context, _ apix.Call, dir string) ([]string, error) {
	var list []string
	for _, path := range m.paths {
		if strings.HasPrefix(path, dir) {
			list = append(list, path)
		}
	}
	return list, nil
}

func (m *media) Sign(_ context.Context, _ apix.Call, path string, expiry time.Duration) (string, error) {
	if expiry != time.Hour {
		return "", errors.New("wrong expiry")
	}
	m.signed++
	return "signed/" + path, nil
}

func (m *media) Upload(_ context.Context, _ apix.Call, path string, wav []byte) (string, error) {
	m.uploadPath, m.uploaded = path, string(wav)
	m.exists = m.uploadErr == nil
	return "public/" + path, m.uploadErr
}

func (m *media) Delete(_ context.Context, _ apix.Call, path string) error {
	m.deleted = append(m.deleted, path)
	return nil
}

func (m *media) Available(context.Context, apix.Call) bool { return !m.down }

func (m *media) Inspect(_ context.Context, _ apix.Call, file []byte) (int, float64, error) {
	if string(file) != "input" {
		return 0, 0, errors.New("bad input")
	}
	return m.rate, m.seconds, m.decodeErr
}

func (m *media) VAD(_ context.Context, _ apix.Call, _ []byte) ([]byte, float64, bool, error) {
	return []byte("processed"), m.duration, m.empty, nil
}

func (m *media) Embedding(_ context.Context, _ apix.Call, wav []byte) ([]float64, error) {
	if string(wav) != "processed" {
		return nil, errors.New("expected processed audio")
	}
	return []float64{0.5, -0.5}, m.extractErr
}

type fixture struct {
	*media
	db    docstoretest.Bench
	uid   string
	kit   *apitest.Kit
	redis func(...string) string
	ttl   func(string) int64
}

func setup(t *testing.T) *fixture {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	f := &fixture{db: db, uid: redistest.Unique(t, "speech"), media: &media{rate: 16000, seconds: 5, duration: 3.75}}
	f.ttl = func(key string) int64 {
		reply, err := client.Do(t.Context(), "TTL", key)
		if err != nil {
			t.Fatal(err)
		}
		return reply.Int
	}
	f.redis = func(args ...string) string {
		reply, err := client.Do(t.Context(), args...)
		if err != nil {
			t.Fatal(err)
		}
		return reply.Str
	}
	unit, err := Unit(Ports{Storage: f.media, Audio: f.media, Records: func(ctx context.Context, c apix.Call) Records {
		s := storetest.Bind(c.Tenant())
		s.Get = func(key string) (string, bool, error) { return client.Get(ctx, key) }
		s.Command = func(args ...string) error { _, e := client.Do(ctx, args...); return e }
		s.Fenced = func(fn func(storetest.Tx) error) error { return runTx(ctx, c, db.Raw.Doc, db.Raw.RunTransaction, fn) }
		return s
	}})
	if err != nil {
		t.Fatal(err)
	}
	f.kit = apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return f
}
