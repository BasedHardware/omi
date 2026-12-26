package userstailstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Revoke begins both journal erasures before the recording purge.
func (s Store) Revoke(ctx context.Context, c apix.Call) error {
	if err := s.authorize(ctx, c, "revoke_recordings"); err != nil {
		return err
	}
	return s.patch(ctx, c, doc{"store_recording_permission": false})
}

// DeletePerson revokes auto-enrollment before deleting the person's record.
func (s Store) DeletePerson(ctx context.Context, c apix.Call, id string) error {
	r, err := docstore.Doc("users", c.Tenant(), "people", id)
	if err != nil {
		return err
	}
	if err = s.authorize(ctx, c, "revoke_person:"+id); err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Delete(r) })
}

// Sample resolves the index once. After GCS returns, remove that path even if indices shifted.
func (s Store) Sample(ctx context.Context, c apix.Call, id string, index int, path string) (string, error) {
	r, err := docstore.Doc("users", c.Tenant(), "people", id)
	if err != nil {
		return "", err
	}
	var found string
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var person doc
		exists, e := tx.Get(r, &person)
		if e != nil {
			return e
		}
		if !exists {
			return userstail.Refuse(404, "Person not found")
		}
		samples := field[[]any](person, "speech_samples")
		if path == "" {
			if index < 0 || index >= len(samples) {
				return userstail.Refuse(404, "Sample not found")
			}
			var valid bool
			found, valid = samples[index].(string)
			if !valid {
				return userstail.Refuse(404, "Sample not found")
			}
			return nil
		}
		i := slices.Index(samples, any(path))
		if i < 0 {
			return nil
		}
		transcripts := field[[]any](person, "speech_sample_transcripts")
		if i < len(transcripts) {
			transcripts = slices.Delete(transcripts, i, i+1)
		}
		if transcripts == nil {
			transcripts = []any{}
		}
		return tx.Update(r, doc{"speech_samples": slices.Delete(samples, i, i+1), "speech_sample_transcripts": transcripts, "speaker_embedding": nil, "speech_sample_source": nil, "updated_at": s.Clock.Now().UTC()})
	})
	return found, err
}

// Level starts a protected migration or completes the current generation.
func (s Store) Level(ctx context.Context, c apix.Call, finish bool) error {
	if !finish {
		if err := s.authorize(ctx, c, "begin_enhanced"); err != nil {
			return err
		}
		return s.patch(ctx, c, doc{"migration_status": doc{"target_level": "enhanced", "status": "in_progress", "started_at": s.Clock.Now().UTC()}})
	}
	return s.user(ctx, c, func(tx *docstore.Tx, r docstore.Ref) error {
		var user doc
		if _, err := tx.Get(r, &user); err != nil {
			return err
		}
		if field[doc](user, "migration_status")["target_level"] != "enhanced" && user["data_protection_level"] != "enhanced" {
			return userstail.Refuse(409, "Migration is no longer current.")
		}
		return tx.Update(r, doc{"migration_status": docstore.DeleteField, "data_protection_level": "enhanced"})
	})
}

func collection(kind string) string {
	return map[string]string{"conversation": "conversations", "chat": "messages", "memory": "memories"}[kind]
}

// Inventory scans only the authenticated user's protection and visibility fields.
func (s Store) Inventory(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	r, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return nil, err
	}
	var out []doc
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		out = []doc{}
		for _, kind := range []string{"conversation", "memory", "chat"} {
			if e := inventoryKind(tx, r, kind, &out); e != nil {
				return e
			}
		}
		return nil
	})
	return out, err
}

// Migrate delegates multipart transcripts and photos to their shared authority.
func (s Store) Migrate(ctx context.Context, c apix.Call, kind, target string, ids []string) error {
	if target != "enhanced" && target != "standard" {
		return errors.New("unsupported protection level")
	}
	if kind == "conversation" {
		if err := s.fence(ctx, c); err != nil {
			return err
		}
		return s.Authority.ConversationMigration(ctx, c, target, ids)
	}
	key := "content"
	if kind == "chat" {
		key = "text"
	}
	for _, id := range ids {
		r, err := docstore.Doc("users", c.Tenant(), collection(kind), id)
		if err != nil {
			return err
		}
		if err = s.migrateText(ctx, c, r, key, target); err != nil {
			return err
		}
	}
	return nil
}

func (s Store) migrateText(ctx context.Context, c apix.Call, r docstore.Ref, key, target string) error {
	uid := c.Tenant()
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var d doc
		exists, err := tx.Get(r, &d)
		if err != nil || !exists || playback.Quarantined(d) {
			return err
		}
		enhanced := d["data_protection_level"] == "enhanced"
		if enhanced == (target == "enhanced") {
			return nil
		}
		patch := doc{"data_protection_level": target}
		if v, ok := d[key].(string); ok {
			if enhanced {
				var raw []byte
				raw, err = s.Codec.Open(uid, v)
				patch[key] = string(raw)
			} else {
				patch[key], err = s.Codec.Seal(uid, []byte(v))
			}
			if err != nil {
				return err
			}
		}
		if key == "content" && !enhanced {
			if err = s.sealEvidence(uid, d, patch); err != nil {
				return err
			}
		}
		return tx.Update(r, patch)
	})
}

// sealEvidence seals a memory's quotes with its text, as Python's _encrypt_memory_data does.
func (s Store) sealEvidence(uid string, d, patch doc) error {
	quotes, ok := d["evidence"].([]any)
	if !ok {
		return nil
	}
	raw, err := json.Marshal(quotes)
	if err != nil {
		return err
	}
	patch["evidence"], err = s.Codec.Seal(uid, raw)
	return err
}

func inventoryKind(tx *docstore.Tx, r docstore.Ref, kind string, out *[]doc) error {
	scan := docstore.GroupScan{Collection: collection(kind), Limit: 200, Fields: append([]string{"data_protection_level", "visibility", "deleted"}, playback.PairingReadFields()...)}
	for {
		rows, e := tx.ScanChildren(r, scan)
		if e != nil {
			return e
		}
		for _, row := range rows {
			v := row.Fields["visibility"]
			if row.Fields["data_protection_level"] == "enhanced" || playback.Quarantined(row.Fields) || kind == "conversation" && (v == "shared" || v == "public" || row.Fields["deleted"] == true) {
				continue
			}
			*out = append(*out, doc{"type": kind, "id": row.Path[strings.LastIndexByte(row.Path, '/')+1:]})
		}
		if len(rows) < scan.Limit {
			break
		}
		scan, e = scan.AfterRow(rows[len(rows)-1])
		if e != nil {
			return e
		}
	}
	return nil
}
