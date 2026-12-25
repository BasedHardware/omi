// Package transcribehttpstore implements the request-scoped speech profile
// records over bound Redis commands and fenced document transactions.
package transcribehttpstore

import (
	"errors"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Tx matches the subset of docstore.Tx used by this unit, with R = docstore.Ref.
type Tx[R any] interface {
	Get(R, any) (bool, error)
	Update(R, map[string]any) error
	IncrementCounters(R, map[string]any) error
}

// Store binds one request. Doc is docstore.Doc and Fenced runs its callback
// under Store.Fenced for Owner. Get and Command use the request's Redis client.
// Command absorbs connection and maxmemory failures per redis_db.py:455-483.
// URLNamespace is empty unless speech and derived audio share a bucket.
type Store[R any] struct {
	Owner, URLNamespace string
	Clock               clock.Clock
	Doc                 func(string, string, ...string) (R, error)
	Fenced              func(func(Tx[R]) error) error
	Get                 func(string) (string, bool, error)
	Command             func(...string) error
}

func (s Store[R]) durationKey() string { return "users:" + s.Owner + ":speech_profile_duration" }

// Duration fails open when the hint is unreadable.
func (s Store[R]) Duration() float64 {
	raw, ok, err := s.Get(s.durationKey())
	if err != nil || !ok {
		return 0
	}
	seconds, err := strconv.ParseFloat(raw, 64)
	if err != nil || math.IsNaN(seconds) || math.IsInf(seconds, 0) {
		return 0
	}
	return seconds
}

// SaveDuration stores Python's float spelling without expiry.
func (s Store[R]) SaveDuration(seconds float64) {
	raw := strconv.FormatFloat(seconds, 'f', -1, 64)
	if seconds != 0 && !strings.Contains(raw, ".") {
		raw += ".0"
	}
	if err := s.Command("SET", s.durationKey(), raw); err != nil {
		return
	}
}

func (s Store[R]) urlKey(path string) string {
	if s.URLNamespace != "" {
		path = s.URLNamespace + "/" + path
	}
	return "urls:" + path
}

// URL reads only names under this owner.
func (s Store[R]) URL(path string) (string, error) {
	if !strings.HasPrefix(path, s.Owner+"/") {
		return "", errors.New("foreign speech profile")
	}
	url, _, err := s.Get(s.urlKey(path))
	return url, err
}

// SaveURL expires a second before the hour-long signature.
func (s Store[R]) SaveURL(path, url string) error {
	if strings.HasPrefix(path, s.Owner+"/") {
		return s.Command("SET", s.urlKey(path), url, "EX", "3599")
	}
	return errors.New("foreign speech profile")
}

// SaveEmbedding updates only an existing user.
func (s Store[R]) SaveEmbedding(vector []float64) error {
	user, err := s.Doc("users", s.Owner)
	if err != nil {
		return err
	}
	return s.Fenced(func(tx Tx[R]) error {
		return tx.Update(user, map[string]any{"speaker_embedding": vector, "speaker_embedding_updated_at": s.Clock.Now().UTC()})
	})
}

// Retract returns the paths removed by the committed attempt only.
func (s Store[R]) Retract(person, memory string) ([]string, error) {
	ref, err := s.Doc("users", s.Owner, "people", person)
	if err != nil {
		return nil, err
	}
	gen, err := s.Doc("users", s.Owner, "people_meta", "generation")
	if err != nil {
		return nil, err
	}
	var ids map[string]bool
	err = s.Fenced(func(tx Tx[R]) error {
		var data map[string]any
		_, readErr := tx.Get(ref, &data)
		ids = teachingIDs(data, memory)
		return readErr
	})
	if err != nil || len(ids) == 0 {
		return nil, err
	}
	var paths []string
	err = s.Fenced(func(tx Tx[R]) error {
		paths = nil
		var data map[string]any
		found, readErr := tx.Get(ref, &data)
		if readErr != nil || !found {
			return readErr
		}
		fields, removed := retract(data, memory, ids)
		if fields == nil {
			// Fence in-flight teaching even if another writer replaced the sample.
			fields = map[string]any{}
		}
		fields["updated_at"] = s.Clock.Now().UTC()
		if updateErr := tx.Update(ref, fields); updateErr != nil {
			return updateErr
		}
		paths = removed
		return tx.IncrementCounters(gen, map[string]any{"generation": int64(1)})
	})
	if err != nil {
		return nil, err
	}
	return paths, nil
}
