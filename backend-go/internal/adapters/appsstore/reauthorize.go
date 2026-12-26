package appsstore

import (
	"context"
	"encoding/json"
	"time"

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
	var row map[string]any
	found, err := s.docs.ReadGlobal(ctx, ref, &row)
	if err != nil {
		return reg, err
	}
	if !found || len(row) == 0 {
		return reg, missingRegistration()
	}
	if owner, ok := row["uid"].(string); ok && owner != "" {
		marker, readErr := s.docs.ReadDeletionMarker(ctx, owner)
		if readErr != nil {
			return reg, readErr
		}
		if docstore.Blocks(marker != nil, marker[markerStatusField]) {
			return reg, missingRegistration()
		}
	}
	if row["uid"] != uid {
		return reg, &apix.Error{Status: 403, Reason: apix.ReasonInvalidRequest, Detail: "Not authorized"}
	}
	ext, valid := row["external_integration"].(map[string]any)
	tokens, ok := ext["mcp_oauth_tokens"].(map[string]any)
	if (!valid && row["external_integration"] != nil) || (!ok && ext["mcp_oauth_tokens"] != nil) {
		return reg, &apix.Error{Status: 500, Reason: appscatalog.ReasonRecordMalformed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	if server, ok := ext["mcp_server_url"].(string); ok {
		reg.Server = server
	}
	if client, ok := tokens["client_id"].(string); ok {
		reg.Client = client
	}
	if redirect, ok := tokens["redirect_uri"].(string); ok {
		reg.Redirect = redirect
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
	data, err := json.Marshal(map[string]string{"app_id": id, "uid": uid})
	if err != nil {
		return err
	}
	if err = s.docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return err
	}
	if err = s.redis.SetEX(ctx, "mcp_oauth_state:"+state, string(data), 10*time.Minute); err != nil {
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
