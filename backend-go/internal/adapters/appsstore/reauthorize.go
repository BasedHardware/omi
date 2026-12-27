package appsstore

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func missingRegistration() error {
	return &apix.Error{Status: 404, Reason: appscatalog.ReasonAppNotFound, Detail: "App not found"}
}

// Registration bypasses the public cache, which omits OAuth data.
func (s *Store) Registration(ctx context.Context, c apix.Call, id string) (appscatalog.Registration, error) {
	var reg appscatalog.Registration
	uid, err := tenant(c)
	if err != nil {
		return reg, err
	}
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return reg, err
	}
	readErr := s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var row map[string]any
		found, err := tx.Get(ref, &row)
		if err != nil {
			return err
		}
		if !found || len(row) == 0 {
			return missingRegistration()
		}
		if row["uid"] != uid {
			if checkErr := checkCreator(tx, storedString(row["uid"])); checkErr != nil {
				return checkErr
			}
			return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Not authorized"}
		}
		reg, err = registration(tx, row)
		return err
	})
	return reg, readErr
}

func registration(tx *docstore.Tx, row map[string]any) (appscatalog.Registration, error) {
	var reg appscatalog.Registration
	ext, valid := row["external_integration"].(map[string]any)
	tokens, ok := ext["mcp_oauth_tokens"].(map[string]any)
	if (!valid && appscatalog.Present(row["external_integration"])) || (!ok && appscatalog.Present(ext["mcp_oauth_tokens"])) {
		return reg, appscatalog.ErrAppMalformed
	}
	// Compare the original values first. Python treats two missing URLs as
	// equal, so incomplete registrations reach the route's 422 check.
	server := ext["mcp_server_url"]
	if !appscatalog.Present(server) {
		server = tokens["registered_server_url"]
	}
	reg.Server, ok = server.(string)
	if !ok && server != nil {
		return reg, appscatalog.ErrAppMalformed
	}
	reg.Client = storedString(tokens["client_id"])
	reg.Redirect = storedString(tokens["redirect_uri"])
	if appscatalog.Present(row["has_draft"]) {
		err := draftApproval(tx, row)
		if err != nil && !errors.Is(err, appscatalog.ErrAppMissing) {
			return reg, err
		}
		candidate, valid := row["external_integration"].(map[string]any)
		if !valid && appscatalog.Present(row["external_integration"]) {
			return reg, appscatalog.ErrAppMalformed
		}
		if err != nil || candidate["mcp_server_url"] != server {
			return reg, &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "Approve the server change before signing in"}
		}
	}
	return reg, nil
}

// SaveChallenge writes single-use state first, rotates the verifier, then invalidates the cache.
func (s *Store) SaveChallenge(ctx context.Context, c apix.Call, id, state, verifier string) error {
	uid, err := tenant(c)
	if err != nil {
		return err
	}
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return err
	}
	data := `{"app_id": ` + stateString(id) + `, "uid": ` + stateString(uid) + `}`
	if err = s.docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return err
	}
	if err = s.redis.SetEX(ctx, "mcp_oauth_state:"+state, data, 10*time.Minute); err != nil {
		return &apix.Error{Status: 500, Reason: appscatalog.ReasonCacheUnavailable, Detail: "Failed to initialize OAuth flow"}
	}
	err = s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var app struct {
			UID string `firestore:"uid"`
		}
		found, readErr := tx.Get(ref, &app)
		if readErr != nil {
			return readErr
		}
		if !found || app.UID != uid {
			return missingRegistration()
		}
		return tx.Update(ref, map[string]any{"external_integration.mcp_oauth_tokens.code_verifier": verifier})
	})
	if err != nil {
		return err
	}
	if _, err = s.redis.Del(ctx, "apps:projection:v2:"+id); err != nil {
		return cacheDown(err)
	}
	return nil
}

// stateString matches json.dumps with its default ASCII escaping for Redis.
func stateString(value string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range utf16.Encode([]rune(value)) {
		switch r {
		case '"', '\\':
			b.WriteByte('\\')
			b.WriteByte(byte(r))
		case '\b', '\f', '\n', '\r', '\t':
			b.WriteString(map[uint16]string{'\b': `\b`, '\f': `\f`, '\n': `\n`, '\r': `\r`, '\t': `\t`}[r])
		default:
			if r < ' ' || r > '~' {
				_, _ = fmt.Fprintf(&b, `\u%04x`, r)
			} else {
				b.WriteByte(byte(r))
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}
