// Package appswritestore implements the apps mutation store over request-bound
// Firestore transactions and Redis commands. No request capability is retained.
package appswritestore

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"time"
)

type record = map[string]any

// Tx is valid only in one fenced transaction. Paths alternate collections and IDs.
type Tx interface {
	Get(...string) (record, error)
	Create(record, ...string) error
	Set(record, ...string) error
	Update(record, ...string) error
	Delete(...string) error
}

// Store is constructed per request. Run must bind Store.Fenced to the caller,
// Command binds redisx.Do and FindPersona performs the owner-filtered query.
type Store struct {
	UID          string
	CacheFailure func()
	Run          func(func(Tx) error) error
	Command      func(...string) (string, int64, error)
	FindPersona  func(string) (record, error)
	// FindReviews reads every plugins_data/{id}/reviews document, keyed by reviewer uid.
	FindReviews func(string) (map[string]record, error)
	// FindUsernameOwner returns the uid of a persona doc (capabilities contain "persona")
	// holding the username, or "". Ordinary apps never hold a persona username.
	FindUsernameOwner func(string) (string, error)
	Now               time.Time
}

// Persona reads the user's default clone.
func (s Store) Persona() (map[string]any, error) { return s.FindPersona(s.UID) }

const apps = "plugins_data"

func valid(id string) bool { return id != "" && id != "." && id != ".." && !strings.Contains(id, "/") }

// Lookup returns the visible record and tester status under the caller's fence.
func (s Store) Lookup(id string) (map[string]any, bool, error) {
	var app record
	var tester bool
	err := s.Run(func(tx Tx) error {
		var err error
		app, tester, err = s.lookup(tx, id)
		return err
	})
	if err == nil && app != nil {
		// Projection writes are best effort. A reader can rebuild from Firestore.
		if cacheErr := s.warm(id, app); cacheErr != nil && s.CacheFailure != nil {
			s.CacheFailure()
		}
	}
	return app, tester, err
}

func (s Store) lookup(tx Tx, id string) (record, bool, error) {
	app, err := tx.Get(apps, id)
	if err != nil || app == nil {
		return nil, false, err
	}
	owner, identified := app["uid"].(string)
	if identified && owner != "" {
		marker, e := tx.Get("account_deletions", owner)
		if e != nil {
			return nil, false, e
		}
		if marker != nil && marker["wipe_status"] != "cancelled" && marker["wipe_status"] != "billing_failed" {
			return nil, false, nil
		}
	}
	tester, err := tx.Get("testers", s.UID)
	if err != nil {
		return nil, false, err
	}
	if owner != s.UID && !visible(app, tester != nil) {
		return nil, tester != nil, nil
	}
	redact(app)
	redactNested(app["external_integration"])
	return app, tester != nil, nil
}

func visible(app record, tester bool) bool {
	ext, integration := app["external_integration"].(record)
	if url, ok := ext["mcp_server_url"].(string); integration && ok && url != "" {
		return app["approved"] == true && app["private"] != true
	}
	return app["private"] != true || tester
}

// Recheck the snapshot used for authorization and any D5 work on every retry.
func (s Store) checked(id string, old record, ownerOnly bool, write func(Tx) error) error {
	return s.Run(func(tx Tx) error {
		app, _, err := s.lookup(tx, id)
		if err != nil {
			return err
		}
		if app == nil || (ownerOnly && app["uid"] != s.UID) || !same(app, old) {
			return errors.New("appswrite: app changed")
		}
		return write(tx)
	})
}

func same(a, b record) bool {
	x, err := json.Marshal(a)
	y, other := json.Marshal(b)
	return err == nil && other == nil && bytes.Equal(x, y)
}

// Create never overwrites a concurrent registration.
func (s Store) Create(id string, data record) error {
	if data["uid"] != s.UID || data["id"] != id || !valid(id) {
		return errors.New("appswrite: invalid identity")
	}
	return s.Run(func(tx Tx) error { return tx.Create(data, apps, id) })
}

// Change updates in place. A nil patch deletes just the parent document.
func (s Store) Change(id string, old, patch record, approved, popular bool) error {
	err := s.checked(id, old, true, func(tx Tx) error {
		if patch == nil {
			return tx.Delete(apps, id)
		}
		if _, ok := patch["uid"]; ok {
			return errors.New("appswrite: immutable owner")
		}
		return tx.Update(patch, apps, id)
	})
	if err != nil {
		return err
	}
	return s.invalidate(id, approved, popular)
}

// Key creates a hash-only child or revokes an existing one.
func (s Store) Key(id, key string, old, data record) (bool, error) {
	found := false
	err := s.checked(id, old, true, func(tx Tx) error {
		path := []string{apps, id, "api_keys", key}
		if data != nil {
			found = true
			return tx.Create(data, path...)
		}
		current, e := tx.Get(path...)
		found = current != nil
		if e != nil || !found {
			return e
		}
		return tx.Delete(path...)
	})
	return found, err
}
