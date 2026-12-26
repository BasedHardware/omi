// Package devapistore adapts Firestore and Redis for Developer API reads.
package devapistore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	appID         = "developer_api"
	devCollection = "dev_api_keys"
	cacheVersion  = 1
	prefix        = "omi_dev_"
)

// TouchKey sets last_used_at within the owner’s deletion fence and writes nothing else. An
// absent document returns docstore.ErrMissing. A blocked owner is not written and not
// refused here: apix's deletion gate answers Python's 403.
type TouchKey func(ctx context.Context, owner, id string, at time.Time) error

// Authenticator verifies Developer API bearer credentials before apix's deletion gate.
type Authenticator struct {
	scan  func(context.Context, string) ([]docstore.ScanRow, error)
	cache Cache
	now   clock.Clock
	touch TouchKey
}

// NewAuthenticator requires an update capability for the credential collection.
func NewAuthenticator(keys *docstore.Store, cache Cache, now clock.Clock, touch TouchKey) (*Authenticator, error) {
	if keys == nil || cache.client == nil || now == nil || touch == nil {
		return nil, errors.New("developer credential store requires Firestore, Redis, clock and key update")
	}
	return &Authenticator{scan: keys.LookupDeveloperGrant, cache: cache, now: now, touch: touch}, nil
}

type credential struct {
	UserID  string   `json:"user_id"`
	Scopes  []string `json:"scopes"`
	KeyID   string   `json:"key_id"`
	AppID   string   `json:"app_id"`
	Version int      `json:"auth_context_version"`
}

// Authenticate identifies the owner and retains the normalized grant in the principal.
func (a *Authenticator) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	hash, refusal := bearerHash(in.Header("Authorization"))
	if refusal != nil {
		return apix.Principal{}, refusal
	}
	key, refusal := a.lookup(ctx, hash, true)
	if refusal != nil {
		return apix.Principal{}, refusal
	}
	subject := "dev:" + key.UserID + ":" + appID + ":" + key.KeyID
	if in.URLPath == "/v1/dev/key" {
		subject = "app:developer_api:key:" + key.KeyID
	}
	return apix.Principal{
		Class: apix.AuthDevAPIKey, Tenant: key.UserID, Scopes: key.Scopes,
		RateKey: subject,
	}, nil
}

func bearerHash(header string) (string, *apix.Error) {
	secret, ok := strings.CutPrefix(header, "Bearer ")
	if !ok {
		return "", unauthenticated("Missing or invalid Authorization header. Must be 'Bearer API_KEY'")
	}
	if strings.HasPrefix(secret, "omi_mcp_") {
		return "", unauthenticated("MCP API keys (omi_mcp_...) only authenticate the MCP endpoints under /v1/mcp/ " +
			"(for example GET /v1/mcp/memories, GET /v1/mcp/conversations) and the MCP server at /v1/mcp/sse. " +
			"This endpoint requires a Developer API key (Settings -> Developer -> Create Key).")
	}
	secret, ok = strings.CutPrefix(secret, prefix)
	if !ok || !lowerHex(secret, 32) {
		return "", unauthenticated("Malformed Developer API key. Expected omi_dev_ followed by 32 hexadecimal characters; " +
			"copy the full secret, not the displayed key prefix.")
	}
	digest := sha256.Sum256([]byte(secret))
	return hex.EncodeToString(digest[:]), nil
}

func lowerHex(value string, size int) bool {
	return len(value) == size && strings.IndexFunc(value, func(r rune) bool {
		return (r < '0' || r > '9') && (r < 'a' || r > 'f')
	}) < 0
}

// lookup follows Python's _get_api_key_auth_result (dev_api_key.py:221-336). useCache is its
// cache_available: an unreadable revocation marker reloads the lookup once without the
// positive cache. After that reload an unknown key gets 401 and a key whose revocation status
// is still indeterminate gets 503; this differs from Python on two replay vectors by design
// (SCA-9223). A readable marker refuses at each checkpoint: entry, after a cache hit, after
// the Firestore read, in the atomic fill, and after the stamp.
func (a *Authenticator) lookup(ctx context.Context, hash string, useCache bool) (credential, *apix.Error) {
	switch a.cache.marker(ctx, hash) {
	case revoked:
		return credential{}, unknownKey()
	case unknown:
		if useCache {
			return a.lookup(ctx, hash, false)
		}
	case active:
	}
	if useCache {
		key, state, hit := a.cache.read(ctx, hash)
		if state == revoked {
			return credential{}, unknownKey()
		}
		useCache = state == active
		if hit {
			switch a.cache.marker(ctx, hash) {
			case revoked:
				return credential{}, unknownKey()
			case active:
				return key, nil
			case unknown:
				// An unreadable marker after a hit: read Firestore without the cache.
				useCache = false
			}
		}
	}
	return a.lookupDocument(ctx, hash, useCache)
}

// checkpoint reads the revocation marker after the Firestore read and after the stamp, and
// reports whether the lookup ends there: 401 for a revoked key; for an unreadable marker,
// Python's one reload without the cache, or 503 once the cache is already off.
func (a *Authenticator) checkpoint(ctx context.Context, hash string, useCache bool) (credential, *apix.Error, bool) {
	switch a.cache.marker(ctx, hash) {
	case revoked:
		return credential{}, unknownKey(), true
	case unknown:
		if useCache {
			key, refusal := a.lookup(ctx, hash, false)
			return key, refusal, true
		}
		return credential{}, unavailable(), true
	case active:
	}
	return credential{}, nil, false
}

func (a *Authenticator) lookupDocument(ctx context.Context, hash string, useCache bool) (credential, *apix.Error) {
	rows, err := a.scan(ctx, hash)
	if err != nil {
		return credential{}, internalError()
	}
	if len(rows) == 0 {
		return credential{}, unknownKey()
	}
	if answer, refusal, done := a.checkpoint(ctx, hash, useCache); done {
		return answer, refusal
	}
	row := rows[0]
	key, _ := decodeCredential(row.Fields, rowID(row.Path))
	if !validIdentity(key) {
		return credential{}, unknownKey()
	}
	if useCache {
		// The Lua fill never writes over a marker, and as in Python its outcome, a Redis
		// error included, does not decide the answer: cache_dev_api_key fails open
		// (redis_db.py:145-160, :918) and the marker read after the stamp decides.
		a.cache.fill(ctx, hash, key)
	}
	// Python fills, then stamps (dev_api_key.py:302-324).
	switch err := a.touch(ctx, key.UserID, key.KeyID, a.now.Now()); {
	case errors.Is(err, docstore.ErrMissing):
		return credential{}, unknownKey()
	case errors.Is(err, docstore.ErrPath):
		// The uid is not a document id, so no deletion fence can guard a write. Python's
		// fence raises reading it and answers 503 (endpoints.py:103-118); apix's gate does
		// the same, so the key is admitted unstamped.
	case err != nil:
		return credential{}, internalError()
	}
	if answer, refusal, done := a.checkpoint(ctx, hash, useCache); done {
		return answer, refusal
	}
	return key, nil
}

func decodeCredential(fields map[string]any, id string) (credential, bool) {
	uid := textField(fields, "user_id")
	scopes, reusable := rules.Scopes(fields["scopes"])
	return credential{UserID: uid, KeyID: id, AppID: appID, Scopes: scopes, Version: cacheVersion}, reusable
}

// decodeCache validates a cached JSON object as _valid_cached_auth_context does. An invalid
// one is a miss, refilled from Firestore.
func decodeCache(data map[string]any) (credential, bool) {
	if data["auth_context_version"] != float64(cacheVersion) || data["app_id"] != appID {
		return credential{}, false
	}
	id := textField(data, "key_id")
	key, validScopes := decodeCredential(data, id)
	return key, validIdentity(key) && validScopes
}

// validIdentity is api_key_auth_user_id plus a non-empty key id (api_key_metadata.py:209-216,
// dev_api_key.py:284-287). A uid that is not a document id passes, as in Python, and meets
// the deletion gate's 503.
func validIdentity(key credential) bool {
	return key.UserID != "" && key.KeyID != "" && strings.TrimSpace(key.UserID) == key.UserID && !containsSecret(key.UserID)
}

func containsSecret(value string) bool {
	for i := range len(value) {
		if (strings.HasPrefix(value[i:], prefix) || strings.HasPrefix(value[i:], "omi_mcp_")) &&
			len(value)-i >= len(prefix)+32 && lowerHex(value[i+len(prefix):i+len(prefix)+32], 32) {
			return true
		}
	}
	return false
}

func rowID(path string) string {
	return path[strings.LastIndexByte(path, '/')+1:]
}

func unauthenticated(detail string) *apix.Error {
	return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: detail}
}

func unknownKey() *apix.Error {
	return unauthenticated("Unknown or revoked Developer API key. Check the full secret or create a new key.")
}

// unavailable refuses a key whose revocation marker cannot be read.
func unavailable() *apix.Error {
	return &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authentication temporarily unavailable"}
}

// internalError is FastAPI's answer to an exception nothing handles, which is what Python's
// key check raises on a Firestore failure in the lookup or the stamp:
// 500, text/plain "Internal Server Error" (Starlette's ServerErrorMiddleware).
func internalError() *apix.Error {
	return &apix.Error{
		Status: 500, Reason: apix.ReasonAuthUnavailable, Raw: []byte("Internal Server Error"),
		Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
	}
}
