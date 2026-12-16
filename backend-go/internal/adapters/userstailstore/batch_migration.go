package userstailstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// BatchMigration supplies the conversation authority for the isolated batch
// endpoint. Text rows use the same fenced codec as single-object migrations.
type BatchMigration struct{ Store }

// Migrate never acknowledges a conversation before its photos and undo copies
// have the same protection. Retry the entire fenced operation on contention.
func (s BatchMigration) Migrate(ctx context.Context, c apix.Call, kind, target string, ids []string) error {
	if kind != "conversation" {
		return s.Store.Migrate(ctx, c, kind, target, ids)
	}
	if target != "standard" && target != "enhanced" {
		return crypt.ErrUnreadable
	}
	uid := c.Tenant()
	for _, id := range ids {
		err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
			return s.conversation(tx, uid, id, target)
		})
		if err != nil {
			return err
		}
	}
	return nil
}

func (s BatchMigration) conversation(tx *docstore.Tx, uid, id, target string) error {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return err
	}
	var row doc
	exists, err := tx.Get(ref, &row)
	if err != nil || !exists || row["deleted"] == true || row["visibility"] == "shared" || row["visibility"] == "public" {
		return err
	}
	priors, err := stalePriors(tx, uid, id, target, row)
	if err != nil {
		return err
	}
	photos, err := s.photoUpdates(tx, ref, uid, id, target)
	if err != nil {
		return err
	}
	if protection(row) != target {
		patch, e := s.protectConversation(uid, id, target, row)
		if e != nil {
			return e
		}
		if err = tx.Update(ref, patch); err != nil {
			return err
		}
	}
	for photo, patch := range photos {
		if err = tx.Update(photo, patch); err != nil {
			return err
		}
	}
	for prior, cid := range priors {
		if err = tx.Set(prior, doc{"id": cid, "purged": "protection", "recorded_at": docstore.ServerTimestamp}); err != nil {
			return err
		}
	}
	return nil
}

func protection(row doc) string {
	if _, ok := row["data_protection_level"]; !ok {
		return "standard"
	}
	return field[string](row, "data_protection_level")
}

func (s BatchMigration) protectConversation(uid, id, target string, row doc) (doc, error) {
	if protection(row) != "standard" && protection(row) != "enhanced" {
		return nil, crypt.ErrUnreadable
	}
	patch := doc{"data_protection_level": target}
	for name, prefix := range map[string]byte{"transcript_segments": '[', "manual_speaker_assignments": '{',
		"open_loop_extractions": '{', "speaker_match_scores": '[', "user_corrections": '['} {
		value := row[name]
		if value == nil {
			continue
		}
		if pointer, ok := value.(doc); ok && name == "transcript_segments" {
			if !trackedParts(id, pointer, row["transcript_part_retirement_tracked"]) {
				return nil, crypt.ErrUnreadable
			}
			continue
		}
		marker := name + "_compressed"
		compressed := name == "speaker_match_scores" || row[marker] == true
		var err error
		if target == "enhanced" {
			patch[name], err = s.Codec.UpgradeJSON(uid, value, compressed, prefix)
		} else {
			patch[name], err = s.Codec.StandardJSON(uid, field[string](row, name), compressed, prefix)
		}
		if err != nil {
			return nil, err
		}
		if name != "speaker_match_scores" {
			patch[marker] = true
		}
	}
	return patch, nil
}

// Python only keeps a multipart manifest in place when its owner-encrypted
// part set matches the retirement marker on this exact parent.
func trackedParts(id string, pointer doc, marker any) bool {
	const codec = "owner_encrypted_binary_v2"
	parts := field[[]any](pointer, "parts")
	tail := field[[]byte](pointer, "tail")
	if pointer["format"] != "omi_transcript_parts_v1" || pointer["body_codec"] != codec || pointer["conversation_id"] != id ||
		len(parts) == 0 || len(parts) > 128 || len(tail) < 29 || len(tail) > 384<<10 {
		return false
	}
	if pointer["decoded_sizes"] != nil {
		sizes := field[[]any](pointer, "decoded_sizes")
		if len(sizes) != len(parts)+1 {
			return false
		}
		for _, raw := range sizes {
			if n, ok := raw.(int64); !ok || n <= 0 || n > 2<<20 {
				return false
			}
		}
	}
	keys := make([]string, len(parts))
	for i, part := range parts {
		key, ok := part.(string)
		if !ok || len(key) != 64 || strings.ToLower(key) != key {
			return false
		}
		if _, err := hex.DecodeString(key); err != nil {
			return false
		}
		keys[i] = key
	}
	slices.Sort(keys)
	return len(slices.Compact(keys)) == len(parts) && marker == fmt.Sprintf("%s:%x", codec, sha256.Sum256([]byte(strings.Join(keys, ""))))
}

func (s BatchMigration) photoUpdates(tx *docstore.Tx, parent docstore.Ref, uid, id, target string) (map[docstore.Ref]doc, error) {
	patches := map[docstore.Ref]doc{}
	scan := docstore.GroupScan{Collection: "photos", Limit: 100, Fields: []string{"base64", "data_protection_level"}}
	err := children(tx, parent, scan, func(key string, row doc) error {
		level := protection(row)
		if level == target {
			return nil
		}
		raw, ok := row["base64"].(string)
		if !ok || level != "standard" && level != "enhanced" {
			return crypt.ErrUnreadable
		}
		ref, err := docstore.Doc("users", uid, "conversations", id, "photos", key)
		if err != nil {
			return err
		}
		if target == "enhanced" {
			raw, err = s.Codec.Seal(uid, []byte(raw))
		} else {
			var plain []byte
			plain, err = s.Codec.Open(uid, raw)
			raw = string(plain)
		}
		patches[ref] = doc{"base64": raw, "data_protection_level": target}
		return err
	})
	return patches, err
}

func priorIDs(id string, row doc) (map[string]bool, error) {
	ids := map[string]bool{id: true}
	if raw := row["sync_merged_from"]; raw != nil {
		donors, ok := raw.([]any)
		if !ok {
			return nil, crypt.ErrUnreadable
		}
		for _, donor := range donors {
			key, ok := donor.(string)
			if !ok {
				return nil, crypt.ErrUnreadable
			}
			ids[key] = true
		}
	}
	return ids, nil
}

func stalePriors(tx *docstore.Tx, uid, id, target string, row doc) (map[docstore.Ref]string, error) {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	ids, err := priorIDs(id, row)
	if err != nil {
		return nil, err
	}
	prior := map[docstore.Ref]string{}
	scan := docstore.GroupScan{Collection: "conversations_v3_backfill_runs", Limit: 100, Fields: []string{"mode"},
		Filters: []docstore.Filter{{Field: "mode", Operator: "==", Value: "rederive-live"}}}
	err = children(tx, user, scan, func(run string, _ doc) error {
		for cid := range ids {
			ref, e := docstore.Doc("users", uid, scan.Collection, run, "conversations_v3_rederive_priors", cid)
			if e != nil {
				return e
			}
			var data doc
			found, e := tx.Get(ref, &data)
			if e != nil {
				return e
			}
			if found && data["purged"] == nil && data["created"] != true && protection(field[doc](data, "raw")) != target {
				prior[ref] = cid
			}
		}
		return nil
	})
	return prior, err
}

func children(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, visit func(string, doc) error) error {
	for {
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		for _, row := range rows {
			if err = visit(row.Path[strings.LastIndexByte(row.Path, '/')+1:], row.Fields); err != nil {
				return err
			}
		}
		if len(rows) < scan.Limit {
			return nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
	}
}
