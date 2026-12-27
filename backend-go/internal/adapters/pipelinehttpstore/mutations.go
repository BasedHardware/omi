package pipelinehttpstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func digest(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }

// Match json.dumps(sort_keys=True,ensure_ascii=True,separators=(',',':')).
func canonical(m row) (string, error) {
	var buf strings.Builder
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(m); err != nil {
		return "", err
	}
	var out strings.Builder
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, u := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, "\\u%04x", u)
		}
	}
	return out.String(), nil
}

func iso(t time.Time) string {
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond() != 0 {
		layout += ".000000"
	}
	return t.UTC().Format(layout + "-07:00")
}

func state(data row, rev time.Time) row {
	title, ok := data["user_title"].(string)
	var value any
	if ok {
		value = title
	} else if structured, valid := data["structured"].(row); valid {
		value = structured["title"]
	}
	visibility := text(data["visibility"])
	if visibility == "" {
		visibility = "private"
	}
	return row{"revision": rev, "title": value, "visibility": visibility, "folder_id": data["folder_id"], "starred": data["starred"] == true}
}

func changes(data, projection, op row) row {
	if op["type"] == "set_starred" {
		if projection["starred"] == op["starred"] {
			return nil
		}
		projection["starred"] = op["starred"]
		return row{"starred": op["starred"]}
	}
	structured := as[row](data["structured"])
	title := op["title"]
	if data["user_title"] == title && structured["title"] == title {
		return nil
	}
	projection["title"] = title
	return row{"user_title": title, "structured.title": title, "summary_due_at": nil}
}

type intent struct {
	m            pipelinehttp.Mutation
	doc, receipt docstore.Ref
	fingerprint  string
}

func (i intent) response() row {
	return row{"client_mutation_id": i.m.ID, "conversation_id": i.m.ConversationID, "conversation": nil, "status": "conflict"}
}

func (i intent) apply(tx *docstore.Tx) error {
	var data, prior row
	rev, err := tx.GetVersion(i.doc, &data)
	if err != nil {
		return err
	}
	// Before the receipt: an earlier answer holds the title too.
	if data["deleted"] == true || playback.Quarantined(data) {
		return pipelinehttp.ErrMissing
	}
	exists, err := tx.Get(i.receipt, &prior)
	if err != nil || exists {
		return err
	}
	if rev.IsZero() {
		return pipelinehttp.ErrMissing
	}
	if data["is_locked"] == true {
		return pipelinehttp.ErrLocked
	}
	result := i.response()
	projection := state(data, rev)
	result["conversation"] = projection
	receipt := row{"schema_version": 1, "client_mutation_id": i.m.ID, "fingerprint": i.fingerprint, "response": result}
	if !rev.Equal(i.m.Base) {
		result["code"] = "base_revision_mismatch"
		return tx.Create(i.receipt, receipt)
	}
	result["status"] = "ok"
	receipt["revision_source"] = "stored"
	if patch := changes(data, projection, i.m.Operation); len(patch) > 0 {
		delete(projection, "revision")
		receipt["revision_source"] = "receipt_update_time"
		if err = tx.Update(i.doc, patch); err != nil {
			return err
		}
	}
	return tx.Create(i.receipt, receipt)
}

func (i intent) read(tx *docstore.Tx) (row, error) {
	var r row
	t, err := tx.GetVersion(i.receipt, &r)
	if err != nil {
		return nil, err
	}
	if t.IsZero() {
		return nil, errors.New("missing receipt")
	}
	if r["fingerprint"] != i.fingerprint || r["client_mutation_id"] != i.m.ID {
		conflict := i.response()
		conflict["code"] = "mutation_id_reused"
		return conflict, nil
	}
	out, ok := r["response"].(row)
	if !ok {
		return nil, errors.New("invalid receipt")
	}
	if r["revision_source"] == "receipt_update_time" {
		projection, valid := out["conversation"].(row)
		if !valid {
			return nil, errors.New("invalid projection")
		}
		projection["revision"] = t
	}
	return out, nil
}

// Mutate commits the projection and its immutable receipt together.
func (s Store) Mutate(ctx context.Context, c apix.Call, m pipelinehttp.Mutation) (pipelinehttp.Object, error) {
	doc, err := docstore.Doc("users", c.Tenant(), "conversations", m.ConversationID)
	if err != nil {
		return nil, err
	}
	receipt, err := docstore.Doc("users", c.Tenant(), "conversations", m.ConversationID, "mutation_receipts", digest(m.ID))
	if err != nil {
		return nil, err
	}
	encoded, err := canonical(row{"operation": m.Operation, "base_revision": iso(m.Base)})
	if err != nil {
		return nil, err
	}
	i := intent{m, doc, receipt, digest(encoded)}
	if err = s.DB.Fenced(ctx, c, c.Tenant(), i.apply); err != nil {
		return nil, err
	}
	var result row
	err = s.DB.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		out, readErr := i.read(tx)
		result = out
		return readErr
	})
	return result, err
}
