// Package devtailstore writes Developer and MCP credentials and their memory grants.
package devtailstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type doc = map[string]any

// Store shares the Redis revocation authority used by the credential verifiers.
type Store struct {
	Docs     *docstore.Store
	Redis    *redisx.Client
	Clock    clock.Clock
	MCPApp   func(any) string
	Generate func() (string, string)
}

// Generate returns an independent document ID and secret suffix.
func Generate() (string, string) {
	var raw [16]byte
	rand.Read(raw[:])
	return uuid.NewString(), hex.EncodeToString(raw[:])
}

// Scopes preserves the explicit validation order and omitted-scope defaults.
func (*Store) Scopes(mcp bool) ([]string, []string) {
	if mcp {
		return mcpscopes.SupportedScopes(), mcpscopes.DefaultScopes()
	}
	return rules.Available(), rules.ReadOnly()
}

func family(mcp bool) (kind, consumer, app string) {
	if mcp {
		return "mcp", "mcp", "mcp-api"
	}
	return "dev", "developer_api", "developer_api"
}

// Issue stores only the digest and preview, exposing the generated secret once.
func (s *Store) Issue(ctx context.Context, c apix.Call, mcp bool, name string, scopes []string, explicit bool) (map[string]any, error) {
	id, secret := s.Generate()
	hash := sha256.Sum256([]byte(secret))
	kind, consumer, app := family(mcp)
	prefix := "omi_" + kind + "_"
	key, err := docstore.Doc(kind+"_api_keys", id)
	if err != nil {
		return nil, err
	}
	data := doc{
		"id": id, "user_id": c.Tenant(), "app_id": app, "hashed_key": hex.EncodeToString(hash[:]),
		"name": name, "key_prefix": prefix + secret[:4] + "..." + secret[28:],
		"created_at": s.Clock.Now().UTC(), "last_used_at": nil, "scopes": scopes,
	}
	if mcp && explicit {
		data["explicit_scopes"] = true
	}
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		if e := tx.Create(key, data); e != nil {
			return e
		}
		return s.seed(tx, owner, consumer, app, id, scopes)
	})
	if err != nil {
		return nil, err
	}
	out := doc{"key": prefix + secret}
	for k := range strings.FieldsSeq("id name key_prefix created_at last_used_at scopes") {
		out[k] = data[k]
	}
	if mcp {
		out["app_id"] = app
		out["voice_inbox"] = nil
		access := mcpscopes.Connectors()["mcp_api_key"]
		out["connector_access"] = doc{"client_ids": access.ClientIDs, "required_scopes": access.RequiredScopes, "default_scopes": access.DefaultScopes}
	}
	return out, nil
}

func grantRef(owner string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "memory_control", "app_key_memory_grants")
}

func (s *Store) seed(tx *docstore.Tx, owner, consumer, app, id string, scopes []string) error {
	read := slices.Contains(scopes, "memories:read") || slices.Contains(scopes, "memories.read")
	write := slices.Contains(scopes, "memories:write") || slices.Contains(scopes, "memories.write")
	if !read && !write {
		return nil
	}
	ref, err := grantRef(owner)
	if err != nil {
		return err
	}
	var allowed []string
	if read {
		allowed = append(allowed, "memories.read")
	}
	if write {
		allowed = append(allowed, "memories.write")
	}
	g := doc{"enabled": true, "default_read": read, "write": write, "archive_read": false, "scopes": allowed}
	payload := doc{"grants": doc{consumer: doc{"apps": doc{app: doc{"keys": doc{id: g}}}}}}
	if consumer == "mcp" {
		payload["updated_at"] = s.Clock.Now().UTC()
	}
	return tx.Merge(ref, payload)
}
