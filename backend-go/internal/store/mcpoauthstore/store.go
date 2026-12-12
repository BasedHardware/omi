// Package mcpoauthstore defines request-scoped storage operations. The caller
// binds all callbacks to the same live request and account deletion fence.
package mcpoauthstore

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strings"
	"time"
)

// Doc is one Firestore document or JSON projection.
type Doc = map[string]any

// Tx runs inside the owner's fenced transaction. Get returns nil for absence.
// Paths are database-relative. Merge uses Firestore MergeAll semantics.
type Tx struct {
	Get     func(string) (Doc, error)
	Create  func(string, Doc) error
	Merge   func(string, Doc) error
	Delete  func(string) error
	Replace func(string, Doc) error
}

// Store binds a single live request to storage capabilities.
type Store struct {
	UID     string
	Now     time.Time
	Fenced  func(owner string, work func(Tx) error) error
	List    func(collection, field, value string) ([]Doc, error)
	Get     func(key string) (string, bool, error)
	Set     func(key, value string, ttl time.Duration) error
	Take    func(key string) (string, bool, error)
	Del     func(...string) error
	Members func(string) ([]string, error)
	Health  func(string, map[string]string, time.Duration) error
}

func valid(id string) bool { return id != "" && id != "." && id != ".." && !strings.Contains(id, "/") }
func (s Store) run(fn func(Tx) error) error {
	if !valid(s.UID) {
		return errors.New("missing owner")
	}
	return s.Fenced(s.UID, fn)
}
func text(d Doc, k string) string { v := valueOrZero[string](d[k]); return v }
func list(v any) []string {
	if ss, ok := v.([]string); ok {
		return slices.Clone(ss)
	}
	a := valueOrZero[[]any](v)
	out := []string{}
	for _, item := range a {
		if str, ok := item.(string); ok {
			out = append(out, str)
		}
	}
	return out
}
func digest(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }
func secret(n int) string {
	b := make([]byte, n)
	rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}
func uuid() string {
	var b [16]byte
	rand.Read(b[:])
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[:4], b[4:6], b[6:8], b[8:10], b[10:])
}

// Integration reads, merges or deletes one owner's integration.
func (s Store) Integration(key string, patch Doc, remove bool) (Doc, error) {
	if !valid(key) {
		return nil, errors.New("bad integration")
	}
	root := "users/" + s.UID
	path := root + "/integrations/" + key
	var result Doc
	err := s.run(func(tx Tx) error {
		d, err := tx.Get(path)
		if err != nil {
			return err
		}
		result = d
		if remove {
			if d == nil {
				return nil
			}
			return tx.Delete(path)
		}
		if patch != nil {
			return tx.Merge(path, s.integrationFields(d, patch))
		}
		result = Doc{"connected": d["connected"] == true, "granted_scopes": list(d["granted_scopes"])}
		if key == "google_calendar" {
			user, e := tx.Get(root)
			if e != nil {
				return e
			}
			selection := valueOrZero[Doc](user["google_calendar_read_selections"])
			result["read_selection_configured"] = len(selection) > 0
		}
		return nil
	})
	return result, err
}

// State is consumed exactly once even when the callback names the wrong provider.
func (s Store) State(provider string, pkce bool) (string, string, error) {
	if !valid(s.UID) {
		return "", "", errors.New("missing owner")
	}
	state := secret(32)
	data, err := json.Marshal(Doc{"uid": s.UID, "app_key": provider, "created_at": s.Now.UTC().Format("2006-01-02T15:04:05.000000-07:00")})
	if err != nil {
		return "", "", err
	}
	challenge := ""
	if pkce {
		verifier := secret(32)
		if err = s.Set("oauth_code_verifier:"+state, verifier, 600*time.Second); err != nil {
			return "", "", err
		}
		challenge = s256(verifier)
	}
	return state, challenge, s.Set("oauth_state:"+state, string(data), 600*time.Second)
}

// Consume claims the state and optional verifier before exchanging a code.
func (s Store) Consume(provider, state string, pkce bool) (string, string, error) {
	raw, ok, err := s.Take("oauth_state:" + state)
	if err != nil || !ok {
		return "", "", err
	}
	var d map[string]string
	if err = json.Unmarshal([]byte(raw), &d); err != nil {
		return "", "", err
	}
	if d["app_key"] != provider || !valid(d["uid"]) {
		return "", "", nil
	}
	verifier := ""
	if pkce {
		verifier, ok, err = s.Take("oauth_code_verifier:" + state)
		if err != nil || !ok || verifier == "" {
			return "", "", err
		}
	}
	return d["uid"], verifier, nil
}

// Webhook reads or writes one URL or status field.
func (s Store) Webhook(kind string, status bool, value *string) (string, bool, error) {
	if !valid(s.UID) || strings.ContainsAny(kind, ":/") {
		return "", false, errors.New("invalid webhook")
	}
	field := "webhook"
	if status {
		field += "_status"
	}
	key := "users:" + s.UID + ":developer:" + field + ":" + kind
	if value == nil {
		return s.Get(key)
	}
	if err := s.Set(key, *value, 0); err != nil {
		return "", false, err
	}
	if status && *value == "true" && s.Health != nil {
		fields := map[string]string{"failure_count": "0", "last_failure_at": "", "last_success_at": fmt.Sprint(s.Now.Unix()), "last_status": "200", "last_error": "", "disabled": "0"}
		if err := s.Health("dev_webhook_health:"+s.UID+":"+kind, fields, 7*24*time.Hour); err != nil {
			return *value, true, err
		}
	}
	return *value, true, nil
}

// CreateKey returns the raw key once and persists only its digest and preview.
func (s Store) CreateKey(name string, scopes []string, explicit bool) (Doc, error) {
	var b [16]byte
	rand.Read(b[:])
	part := hex.EncodeToString(b[:])
	id := uuid()
	d := Doc{"id": id, "name": name, "hashed_key": digest(part), "key_prefix": "omi_mcp_" + part[:4] + "..." + part[28:], "user_id": s.UID, "created_at": s.Now, "last_used_at": nil, "app_id": "mcp-api", "scopes": scopes}
	if explicit {
		d["explicit_scopes"] = true
	}
	err := s.run(func(tx Tx) error {
		if err := tx.Create("mcp_api_keys/"+id, d); err != nil {
			return err
		}
		return s.memoryGrant(tx, "mcp-api", id, scopes)
	})
	if err != nil {
		return nil, err
	}
	out := publicKey(d)
	out["key"] = "omi_mcp_" + part
	return out, nil
}
func (s Store) memoryGrant(tx Tx, app, id string, scopes []string) error {
	read := slices.Contains(scopes, "memories.read")
	write := slices.Contains(scopes, "memories.write")
	if !read && !write {
		return nil
	}
	subset := []string{}
	if read {
		subset = append(subset, "memories.read")
	}
	if write {
		subset = append(subset, "memories.write")
	}
	entry := Doc{"enabled": true, "scopes": subset, "default_read": read, "archive_read": false, "write": write}
	grants := Doc{"mcp": Doc{"apps": Doc{app: Doc{"keys": Doc{id: entry}}}}}
	return tx.Merge("users/"+s.UID+"/memory_control/app_key_memory_grants", Doc{"grants": grants, "updated_at": s.Now})
}
func publicKey(d Doc) Doc {
	out := Doc{}
	for _, k := range []string{"id", "name", "key_prefix", "created_at", "last_used_at", "app_id", "scopes"} {
		out[k] = d[k]
	}
	return out
}

// Keys projects the owner's public key metadata.
func (s Store) Keys() ([]Doc, error) {
	docs, err := s.List("mcp_api_keys", "user_id", s.UID)
	out := []Doc{}
	for _, d := range docs {
		if d["user_id"] == s.UID && s.UID != "" {
			out = append(out, projectKey(d))
		}
	}
	slices.SortFunc(out, func(a, b Doc) int {
		if cmp := recent(b).Compare(recent(a)); cmp != 0 {
			return cmp
		}
		return strings.Compare(text(a, "id"), text(b, "id"))
	})
	return out, err
}

// DeleteKey fences cached credentials before deleting the document.
func (s Store) DeleteKey(id string) error {
	if !valid(id) {
		return nil
	}
	path := "mcp_api_keys/" + id
	return s.run(func(tx Tx) error {
		d, err := tx.Get(path)
		if err != nil || d["user_id"] != s.UID {
			return err
		}
		hash := text(d, "hashed_key")
		if len(hash) != 64 || strings.Trim(hash, "0123456789abcdef") != "" {
			return errors.New("bad key hash")
		}
		if err = s.Set("api_key:revoked:mcp:"+hash, "1", 0); err != nil {
			return err
		}
		if err = s.Del("mcp_api_key:"+hash, "mcp_api_key_auth:"+hash); err != nil {
			return err
		}
		if err = s.removeGrant(tx, id, text(d, "app_id")); err != nil {
			return err
		}
		if err = tx.Delete(path); err != nil {
			return err
		}
		return nil
	})
}

func valueOrZero[T any](v any) T {
	if x, ok := v.(T); ok {
		return x
	}
	var zero T
	return zero
}

func (s Store) integrationFields(d, patch Doc) Doc {
	fields := Doc{"updated_at": s.Now}
	if d == nil {
		fields["created_at"] = s.Now
	}
	for _, k := range []string{"connected", "access_token", "refresh_token", "granted_scopes"} {
		if patch[k] != nil {
			fields[k] = patch[k]
		}
	}
	return fields
}

func (s Store) removeGrant(tx Tx, id, app string) error {
	path := "users/" + s.UID + "/memory_control/app_key_memory_grants"
	state, err := tx.Get(path)
	if err != nil || state == nil {
		return err
	}
	if app == "" {
		app = "mcp-api"
	}
	keys := state
	for _, k := range []string{"grants", "mcp", "apps", app, "keys"} {
		keys = valueOrZero[Doc](keys[k])
	}
	delete(keys, id)
	state["updated_at"] = s.Now
	return tx.Replace(path, state)
}

// Legacy keys remain visible and revocable even when the stored metadata
// contains the complete secret in a display field.
func projectKey(d Doc) Doc {
	key := publicKey(d)
	key["scopes"] = keyScopes(d)
	name := strings.TrimSpace(text(d, "name"))
	raw := regexp.MustCompile("omi_(mcp|dev)_[0-9a-f]{32}")
	if name == "" || raw.MatchString(name) {
		name = "Legacy MCP API key"
	}
	key["name"] = name
	if !regexp.MustCompile("^omi_mcp_[0-9a-f]{4}[.]{3}[0-9a-f]{4}$").MatchString(text(d, "key_prefix")) {
		key["key_prefix"] = "omi_mcp_legacy"
	}
	app := text(d, "app_id")
	if raw.MatchString(app) || !regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$").MatchString(app) {
		key["app_id"] = "mcp-api"
	}
	if _, ok := key["created_at"].(time.Time); !ok {
		key["created_at"] = time.Unix(0, 0).UTC()
	}
	if _, ok := key["last_used_at"].(time.Time); !ok {
		key["last_used_at"] = nil
	}
	return key
}
