package docstore

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"slices"
	"strings"

	"cloud.google.com/go/firestore"
)

const privacyCollection = "batch_pipeline_privacy"

// Conversation authority fields, sorted for comparison with Python's
// CONVERSATION_AUTHORITY_FIELDS. Routine claims updates stay outside the fence.
func conversationAuthorityFields() []string {
	privacyConversationFields := []string{
		"capture_time_trust",
		"data_protection_level",
		"deleted",
		"deleted_spans",
		"home_hidden_reason",
		"is_deleted",
		"is_locked",
		"owner_uid",
		"pre_pairing_quarantined",
		"private_cloud_sync_enabled",
		"record_lane_owner",
		"send_blocked_spans",
		"sync_merged_into",
		"uses_custom_stt",
		"v3_audio_erased",
		"v3_audio_purge_pending",
		"v3_claims_transferred_to",
		"v3_owner_deleted",
		"v3_recording_text_erased",
		"v3_text_erased",
	}
	return privacyConversationFields
}

func privacyTopLevelField(path string) string {
	head, _, _ := strings.Cut(path, ".")
	return strings.Trim(head, "`")
}

func touchesPrivacyFields(fields map[string]any, authority []string) bool {
	for path := range fields {
		if slices.Contains(authority, privacyTopLevelField(path)) {
			return true
		}
	}
	return false
}

func privacyTokenPath(ref Ref, mayChangeExistence bool, fields map[string]any) string {
	// Match Python's batch_privacy_write_fence.authority_tokens. An upsert or
	// unmasked write can change existence or remove omitted policy fields.
	privacyUserFields := []string{"data_protection_level", "migration_status", "private_cloud_sync_enabled", "speaker_auto_enroll_privacy_version", "store_recording_permission"}
	privacyRootAuthorities := []string{"account_deletions", "legal_holds", "legal_hold_deletion_gates"}
	parts := strings.Split(ref.path, "/")
	switch len(parts) {
	case 2:
		if parts[0] == privacyCollection {
			return ref.path
		}
		userAuthority := parts[0] == "users" && (mayChangeExistence || touchesPrivacyFields(fields, privacyUserFields))
		if !userAuthority && !slices.Contains(privacyRootAuthorities, parts[0]) {
			return ""
		}
	case 4:
		conversationAuthority := parts[2] == "conversations" &&
			(mayChangeExistence || touchesPrivacyFields(fields, conversationAuthorityFields()))
		if parts[0] != "users" || (!conversationAuthority && parts[2] != "deleted_conversations") {
			return ""
		}
	default:
		return ""
	}
	return ownerPrivacyTokenPath(parts[1])
}

func ownerPrivacyTokenPath(owner string) string {
	digest := sha256.Sum256([]byte(owner))
	return privacyCollection + "/" + hex.EncodeToString(digest[:])
}

// A Go transaction must never erase or replace the durable purge state with
// metadata alone. The token-only merge below bypasses this entry point.
func validatePrivacyAuthority(fields map[string]any, masked bool) error {
	invalid := errors.New("docstore: privacy authority requires explicit, typed purge state")
	if fields == nil {
		return invalid
	}
	for _, field := range []string{"generation", "blocked", "purging"} {
		for path := range fields {
			if privacyTopLevelField(path) == field && path != field {
				return invalid
			}
		}
		value, present := fields[field]
		if masked && !present {
			continue
		}
		if field == "generation" {
			switch generation := value.(type) {
			case int:
				present = generation >= 0
			case int64:
				present = generation >= 0
			default:
				present = false
			}
		} else {
			_, present = value.(bool)
		}
		if !present {
			return invalid
		}
	}
	return nil
}

func (t *Tx) notePrivacyWrite(ref Ref, mayChangeExistence, masked bool, value any) error {
	fields, isMap := value.(map[string]any)
	path := privacyTokenPath(ref, mayChangeExistence, fields)
	if path == "" {
		return nil
	}
	if path == ref.path {
		if !isMap {
			return errors.New("docstore: privacy authority must survive deletion and requires a field map")
		}
		if err := validatePrivacyAuthority(fields, masked); err != nil {
			return err
		}
	}
	t.schedulePrivacyToken(path)
	return nil
}

// RotateBatchPrivacyToken requests a token rotation at commit. Source changes and
// explicit requests for the same owner share one masked write per transaction.
func (t *Tx) RotateBatchPrivacyToken(owner string) error {
	if _, err := Doc("users", owner); err != nil {
		return err
	}
	t.schedulePrivacyToken(ownerPrivacyTokenPath(owner))
	return nil
}

func (t *Tx) schedulePrivacyToken(path string) {
	if t.privacyPaths == nil {
		t.privacyPaths = make(map[string]struct{})
	}
	t.privacyPaths[path] = struct{}{}
}

// Append one masked owner token write after all writes that affect it. Firestore
// commits them together; each SDK retry builds a new set and a fresh opaque token.
func (t *Tx) rotatePrivacyTokens() error {
	for path := range t.privacyPaths {
		var token [16]byte
		if _, err := rand.Read(token[:]); err != nil {
			return err
		}
		// Match uuid4().hex, including the version and variant bits.
		token[6] = token[6]&0x0f | 0x40
		token[8] = token[8]&0x3f | 0x80
		fields := map[string]any{"memo_token": hex.EncodeToString(token[:]), "memo_schema": 1}
		if err := t.tx.Set(t.store.client.Doc(path), fields, firestore.MergeAll); err != nil {
			return err
		}
	}
	return nil
}

// IncrementCounters merges numeric deltas into an aggregate in the fenced
// transaction. Missing documents and fields start at zero without a read.
func (t *Tx) IncrementCounters(ref Ref, deltas map[string]any) error {
	fields := make(map[string]any, len(deltas))
	for name, delta := range deltas {
		fields[name] = firestore.Increment(delta)
	}
	return t.Merge(ref, fields)
}
