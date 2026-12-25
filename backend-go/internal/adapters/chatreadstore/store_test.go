package chatreadstore

import (
	"context"
	"fmt"
	"math"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type owner string

func (o owner) Tenant() string { return string(o) }
func (owner) Err() error       { return nil }

func TestEmpty(t *testing.T) {
	b := docstoretest.Open(t)
	read := Bind(b.Store.ReadTenant)
	err := read(t.Context(), owner("a"), func(s Snapshot) error {
		rows, found, err := s.History("", "", 100, 0)
		if !found || rows == nil || len(rows) != 0 {
			t.Fatalf("empty: %v %v", rows, found)
		}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestVisibleCursor(t *testing.T) {
	b := docstoretest.Open(t)
	// All rows tie, including automatic rows across ten page boundaries.
	writer := b.Raw.BulkWriter(t.Context())
	for i := range 1110 {
		id := fmt.Sprintf("%04d", i)
		data := Row{"id": id, "plugin_id": nil, "created_at": time.Unix(1, 0)}
		switch {
		case i >= 105:
			data["metadata"] = `{"chatFirstIntentSource":"notification"}`
		case i == 104 || i == 102:
			data["reported"] = true
		case i == 101:
			data["reported"] = "true"
		}
		if _, err := writer.Set(b.Raw.Doc("users/alice/messages/"+id), data); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()
	read := Bind(b.Store.ReadTenant)
	err := read(t.Context(), owner("alice"), func(s Snapshot) error {
		for _, tc := range []struct {
			offset, n int
			want      string
		}{
			{0, 1, "0103"}, {1, 2, "0101,0100"}, {101, 4, "0001,0000"}, {103, 1, ""}, {math.MaxInt, 1, ""},
		} {
			rows, found, err := s.History("", "", tc.n, tc.offset)
			if err != nil {
				return err
			}
			ids := make([]string, len(rows))
			for i, row := range rows {
				ids[i] = optional[string](row["id"])
			}
			if !found || strings.Join(ids, ",") != tc.want {
				t.Errorf("offset %d: %v", tc.offset, ids)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestReadCounts(t *testing.T) {
	b := docstoretest.Open(t)
	for _, id := range []string{"a", "b", "c"} {
		if _, err := b.Raw.Doc("users/u/messages/"+id).Set(t.Context(), Row{"id": id, "created_at": int64(1), "plugin_id": nil, "files_id": []string{"f", "f", "gone"}}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := b.Raw.Doc("users/u/files/f").Set(t.Context(), Row{"id": "f"}); err != nil {
		t.Fatal(err)
	}
	read := Bind(b.Store.ReadTenant)
	err := read(t.Context(), owner("u"), func(s Snapshot) error {
		get, scan := s.Get, s.Scan
		gets, scans, docs := 0, 0, 0
		s.Get = func(path []string, dst any) (bool, error) {
			gets++
			return get(path, dst)
		}
		s.Scan = func(q Query) (Page, error) {
			scans++
			p, err := scan(q)
			docs += len(p.Rows)
			return p, err
		}
		rows, _, err := s.History("", "", 2, 0)
		if err != nil {
			return err
		}
		if scans != 3 || docs != 2 || gets != 2 || len(rows) != 2 || len(optional[[]any](rows[0]["files"])) != 2 {
			t.Errorf("scans=%d docs=%d gets=%d rows=%v", scans, docs, gets, rows)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestDeletedConversations(t *testing.T) {
	b := docstoretest.Open(t)
	set := func(path string, data Row) {
		if _, err := b.Raw.Doc("users/u/"+path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	for id, flags := range map[string]Row{"kept": {}, "gone": {"deleted": true}, "discarded": {"discarded": true}} {
		flags["id"] = id
		set("conversations/"+id, flags)
	}
	set("deleted_conversations/gone", Row{"conversation_id": "gone"})
	set("deleted_conversations/erased", Row{"conversation_id": "erased"})
	for _, id := range []string{"a", "b"} {
		set("messages/"+id, Row{"id": id, "created_at": int64(1), "plugin_id": nil, "memories_id": []string{"gone", "kept", "erased", "discarded", "missing"}})
	}
	read := Bind(b.Store.ReadTenant)
	err := read(t.Context(), owner("u"), func(s Snapshot) error {
		get, markers := s.Get, 0
		s.Get = func(path []string, dst any) (bool, error) {
			if path[0] == "deleted_conversations" {
				markers++
			}
			return get(path, dst)
		}
		rows, _, err := s.History("", "", 10, 0)
		if err != nil {
			return err
		}
		if len(rows) != 2 || markers != 5 {
			t.Fatalf("messages=%d marker reads=%d", len(rows), markers)
		}
		for _, row := range rows {
			linked := []string{}
			for _, doc := range optional[[]any](row["memories"]) {
				linked = append(linked, optional[string](optional[Row](doc)["id"]))
			}
			if ids := fmt.Sprint(row["memories_id"]); ids != "[kept discarded missing]" || strings.Join(linked, ",") != "kept,discarded" {
				t.Errorf("ids=%s conversations=%v", ids, linked)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestShareGrant(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	read := Bind(b.Store.ReadTenant)
	r := Reader[context.Context, Live]{Get: redis.Get, Read: func(ctx context.Context, l Live, visit func(Snapshot) error) error { return read(ctx, l, visit) }}
	token := redistest.Unique(t, "share")
	if _, err := redis.Do(t.Context(), "SET", "chat_share:"+token, `{"uid":"alice","display_name":"A","message_ids":["m"]}`, "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/bob/messages/m").Set(t.Context(), Row{"id": "m"}); err != nil {
		t.Fatal(err)
	}
	uid, name, rows, ok, err := r.Shared(t.Context(), token, func(uid string) Live { return owner(uid) })
	if err != nil || !ok || uid != "alice" || name != "A" || len(rows) != 0 {
		t.Fatalf("grant: %v %v %v", ok, rows, err)
	}
	if _, _, _, found, err := r.Shared(t.Context(), token, func(string) Live { return owner("bob") }); err != nil || found {
		t.Fatal("owner mismatch")
	}
}

func TestAutomatic(t *testing.T) {
	for _, v := range []Row{
		{"type": "goal"}, {"type": "task"}, {"type": "question"}, {"type": "day_summary"},
		{"metadata": Row{"origin": "proactive_notification"}}, {"message_source": "proactive_notification"},
		{"metadata": `{"chatFirstIntentId":"id"}`}, {"metadata": `{"content_blocks":[{"coldStartSequence":1}]}`},
		{"content_blocks": []any{Row{"cold_start_sequence": true}}}, {"sender": "ai", "metadata": `{"continuityKey":"notification:x"}`},
	} {
		if !automatic(v) {
			t.Errorf("visible: %v", v)
		}
	}
	for _, v := range []Row{
		{"type": "text", "metadata": "bad"}, {"sender": "human", "metadata": `{"continuityKey":"notification:x"}`},
		{"content_blocks": []any{}, "metadata": `{"content_blocks":[{"coldStartSequence":1}]}`},
	} {
		if automatic(v) {
			t.Errorf("hidden: %v", v)
		}
	}
}

func TestFence(t *testing.T) {
	b := docstoretest.Open(t)
	b.Mark(t, "alice", Row{"wipe_status": "pending"})
	read := Bind(b.Store.ReadTenant)
	if err := read(t.Context(), owner("alice"), func(Snapshot) error { t.Error("read crossed deletion fence"); return nil }); err == nil {
		t.Fatal("missing denial")
	}
}
