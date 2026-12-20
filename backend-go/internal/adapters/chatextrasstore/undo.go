package chatextrasstore

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Effects bridges canonical ledger operations, reminders and search refresh.
type Effects interface {
	RestoreMemory(context.Context, apix.Call, Inverse) (bool, error)
	Refresh(context.Context, apix.Call, Inverse) error
}

// Inverse is authenticated by the owner's encryption key.
type Inverse struct {
	Kind      string `json:"kind"`
	ID        string `json:"object_id"`
	Before    any    `json:"before"`
	After     any    `json:"after"`
	Operation string `json:"-"`
}

type claim struct {
	ref    docstore.Ref
	data   row
	result chatextras.Receipt
}

func str(v any) string { s := value[string](v); return s }

func get(tx *docstore.Tx, ref docstore.Ref) (row, error) {
	data := row{}
	_, err := tx.Get(ref, &data)
	return data, err
}

func permitted(tx *docstore.Tx, uid, session string) (bool, error) {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return false, err
	}
	ref := user
	if session != "__app_receipts__" {
		ref, err = docstore.Doc("users", uid, "chat_sessions", session)
		if err != nil {
			return false, err
		}
	}
	data, err := get(tx, ref)
	if err != nil || len(data) == 0 || data["deleted"] == true || data["deletion_requested_at"] != nil {
		return false, err
	}
	link := str(data["channel_link_id"])
	if link == "" {
		return true, nil
	}
	account, err := get(tx, user)
	if err != nil || len(account) == 0 {
		return false, err
	}
	identity, err := docstore.Doc("channel_identities", link)
	if err != nil {
		return false, err
	}
	d, err := get(tx, identity)
	return d["active"] == true && d["uid"] == uid && d["generation"] != nil && d["generation"] == data["link_generation"], err
}

func (s *Store) unpack(uid string, value any, dst any) error {
	plain, err := s.Codec.Open(uid, str(value))
	if err != nil {
		return err
	}
	return json.Unmarshal(plain, dst)
}

func (s *Store) claim(tx *docstore.Tx, uid, id string) (claim, error) {
	a := claim{result: chatextras.Receipt{Status: "missing"}}
	ptr, err := docstore.Doc("users", uid, "chat_receipts", id)
	if err != nil {
		return a, err
	}
	pointer, err := get(tx, ptr)
	session := str(pointer["session_id"])
	if err != nil || session == "" {
		return a, err
	}
	if session == "__app_receipts__" {
		a.ref, err = docstore.Doc("users", uid, "chat_receipt_payloads", id)
	} else {
		a.ref, err = docstore.Doc("users", uid, "chat_sessions", session, "channel_undo", id)
	}
	if err != nil {
		return a, err
	}
	a.data, err = get(tx, a.ref)
	if err != nil || a.data["presentation"] == nil {
		return a, err
	}
	var view struct {
		Block row `json:"block"`
	}
	if err = s.unpack(uid, a.data["presentation"], &view); err != nil || len(view.Block) == 0 {
		return a, err
	}
	a.result.Block = publicBlock(view.Block, a.data["undone_at"])
	if a.data["state"] == "done" {
		a.result.Status = "already_undone"
		return a, nil
	}
	expires := value[time.Time](a.data["expires_at"])
	if a.data["state"] != "ready" || !expires.After(s.Clock.Now()) {
		a.result.Status = "unavailable"
		return a, nil
	}
	ok, err := permitted(tx, uid, session)
	if err != nil || !ok {
		a.result.Status = "conflict"
		return a, err
	}
	a.result.Status = "running"
	return a, tx.Update(a.ref, row{"state": "running"})
}

func publicBlock(data row, at any) row {
	block := row{"type": "editReceipt", "undoable": false, "undoneAt": at}
	for _, key := range []string{"id", "receiptId", "targetKind", "targetId", "action", "summary"} {
		block[key] = data[key]
	}
	return block
}

// Undo never replays a running inverse, even if a prior process died before finalization.
func (s *Store) Undo(ctx context.Context, c apix.Call, id string) (chatextras.Receipt, error) {
	uid := c.Tenant()
	var a claim
	err := s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var e error
		a, e = s.claim(tx, uid, id)
		return e
	})
	if err != nil {
		return chatextras.Receipt{}, err
	}
	if a.result.Status == "already_undone" && a.data["undone_at"] != nil {
		return a.result, s.message(ctx, c, id, a.data["undone_at"])
	}
	if a.result.Status != "running" {
		return a.result, nil
	}
	var inv Inverse
	if err = s.unpack(uid, a.data["payload"], &inv); err != nil {
		return chatextras.Receipt{}, err
	}
	inv.Operation = id
	ok, err := s.restore(ctx, c, inv)
	if err != nil || !ok {
		return chatextras.Receipt{Status: "conflict"}, err
	}
	at := s.Clock.Now().UTC().Truncate(time.Microsecond)
	if err = s.finish(ctx, c, id, a.ref, at); err != nil {
		return chatextras.Receipt{}, err
	}
	a.result.Block["undoneAt"] = at
	a.result.Status = "undone"
	return a.result, s.message(ctx, c, id, at)
}

func (s *Store) finish(ctx context.Context, c apix.Call, id string, ref docstore.Ref, at time.Time) error {
	uid := c.Tenant()
	return s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		data, err := get(tx, ref)
		if err != nil {
			return err
		}
		if data["state"] != "running" {
			return errors.New("receipt claim lost")
		}
		if audit, ok := data["audit"].(row); ok && len(audit) > 0 {
			audit["before_hash"], audit["after_hash"] = audit["after_hash"], audit["before_hash"]
			audit["tool"] = "undo:" + str(audit["tool"])
			audit["timestamp"] = at
			target, e := docstore.Doc("users", uid, "chat_edit_audit", "undo_"+id)
			if e != nil {
				return e
			}
			if e = tx.Set(target, audit); e != nil {
				return e
			}
		}
		delete(data, "payload")
		data["state"] = "done"
		data["undone_at"] = at
		return tx.Set(ref, data)
	})
}

func (s *Store) message(ctx context.Context, c apix.Call, id string, at any) error {
	uid := c.Tenant()
	ptr, err := docstore.Doc("users", uid, "chat_receipts", id)
	if err != nil {
		return err
	}
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	return s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		pointer, e := get(tx, ptr)
		mid := strings.TrimSpace(str(pointer["message_id"]))
		if e != nil || mid == "" {
			return e
		}
		rows, e := tx.ScanChildren(parent, docstore.GroupScan{Collection: "messages", Fields: []string{"content_blocks"}, Limit: 1, Filters: []docstore.Filter{{Field: "id", Operator: "==", Value: mid}}})
		if e != nil || len(rows) == 0 {
			return e
		}
		path := strings.Split(rows[0].Path, "/")
		if len(path) != 4 {
			return docstore.ErrPath
		}
		ref, e := docstore.Doc("users", uid, "messages", path[3])
		if e != nil {
			return e
		}
		blocks := value[[]any](rows[0].Fields["content_blocks"])
		stamp := value[time.Time](at)
		for _, v := range blocks {
			b := value[row](v)
			if b["receiptId"] == id {
				b["undoable"] = false
				b["undoneAt"] = stamp.Format(time.RFC3339Nano)
			}
		}
		return tx.Update(ref, row{"content_blocks": blocks})
	})
}
