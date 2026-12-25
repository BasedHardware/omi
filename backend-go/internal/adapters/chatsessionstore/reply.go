package chatsessionstore

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatstream"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var _ chatstream.Messages = (*Store)(nil)

// StreamTarget resolves the app from the explicit owner session before generation.
func (s *Store) StreamTarget(ctx context.Context, call apix.Call, id string) (*string, error) {
	session, err := s.Get(ctx, call, id)
	return session.AppID, err
}

// SaveReply uses a separate storage key and links the logical ID in the same
// fenced transaction. Session deletion during generation must not recreate it.
func (s *Store) SaveReply(ctx context.Context, call apix.Call, r chatstream.Reply) error {
	owner := call.Tenant()
	user, err := docstore.Doc("users", owner)
	if err != nil {
		return storageError(err)
	}
	ref, err := docstore.Doc("users", owner, messages, s.id())
	if err != nil {
		return storageError(err)
	}
	return storageError(s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var profile map[string]any
		if _, err := tx.Get(user, &profile); err != nil {
			return err
		}
		level := textOr(profile["data_protection_level"], "enhanced")
		text := r.Text
		switch level {
		case "standard":
		case "enhanced":
			if s.codec == nil {
				return gatedHistory()
			}
			sealed, err := s.codec.Seal(owner, []byte(text))
			if err != nil {
				return err
			}
			text = sealed
		default:
			return gatedHistory()
		}
		var app, session any
		if r.AppID != nil {
			app = *r.AppID
		}
		if r.SessionID != "" {
			session = r.SessionID
			if err := linkReply(tx, owner, r.SessionID, r.ID); err != nil {
				return err
			}
		}
		return tx.Create(ref, map[string]any{
			"id": r.ID, "text": text, "sender": "ai", "type": "text", "created_at": r.CreatedAt,
			"data_protection_level": level, "app_id": app, "plugin_id": app, "chat_session_id": session,
			"session_id": nil, "reported": false, "from_external_integration": false,
			"files_id": []string{}, "memories_id": []string{}, "content_blocks": r.ContentBlocks(), "rating": nil,
		})
	}))
}

func linkReply(tx *docstore.Tx, owner, id, messageID string) error {
	ref, err := sessionRef(owner, id)
	if err != nil {
		return err
	}
	var fields map[string]any
	ok, err := tx.Get(ref, &fields)
	if err != nil || !ok {
		return err
	}
	ids, valid := fields["message_ids"].([]any)
	if !valid && fields["message_ids"] != nil {
		return gatedHistory()
	}
	if slices.Contains(ids, any(messageID)) {
		return nil
	}
	return tx.Update(ref, map[string]any{"message_ids": append(ids, messageID)})
}
