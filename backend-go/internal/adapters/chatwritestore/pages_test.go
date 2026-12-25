package chatwritestore_test

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestPagedClear(t *testing.T) {
	b := open(t, false)
	b.seed(t, "/chat_sessions/legacy", fields{"plugin_id": nil})
	b.seed(t, "/chat_sessions/older", fields{"plugin_id": nil, "created_at": time.Unix(1, 0)})
	b.seed(t, "/chat_sessions/recent", fields{"plugin_id": nil, "created_at": time.Unix(2, 0)})

	for i := range 201 {
		id := fmt.Sprintf("m-%03d", i)
		b.seed(t, "/messages/"+id, fields{"id": id, "plugin_id": nil, "chat_session_id": "recent"})
	}
	b.seed(t, "/messages/kept", fields{"plugin_id": nil, "chat_session_id": "older"})
	msg := b.call(t, "DELETE", "/v2/messages?app_id=null", "", 200)
	if msg["chat_session_id"] != "older" || b.Exists(t, b.root()+"/chat_sessions/recent") || !b.Exists(t, b.root()+"/chat_sessions/legacy") {
		t.Fatal(msg)
	}
	if b.read(t, "")["chat_context_generation"] != int64(2) {
		t.Fatal("page generation")
	}
	docs, err := b.Raw.Doc(b.root()).Collection("messages").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 2 || !b.Exists(t, b.root()+"/messages/kept") {
		t.Fatal(len(docs), err)
	}
}

func TestRaceWithSessionDelete(t *testing.T) {
	b := open(t, false)
	b.seed(t, "/chat_sessions/s", fields{"plugin_id": "app"})
	b.svc.during = func() {
		if _, err := b.Raw.Doc(b.root() + "/chat_sessions/s").Delete(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	b.call(t, "DELETE", "/v2/messages?chat_session_id=s", "", 404)
	if b.Exists(t, b.root()+"/chat_sessions/s") {
		t.Fatal("resurrected session")
	}
}

func TestRefusalBeforeWrite(t *testing.T) {
	b := open(t, false)
	b.seed(t, "/messages/m", fields{"id": "m", "rating": 1})
	b.call(t, "PATCH", "/v2/messages/m/rating", `{"comment":"`+strings.Repeat("x", 1001)+`"}`, 422)
	if b.read(t, "/messages/m")["rating"] != int64(1) {
		t.Fatal("invalid request mutated data")
	}
	b.Mark(t, b.uid, fields{})
	b.call(t, "POST", "/v1/initial-message", "", 403)
	if b.svc.calls != 0 {
		t.Fatal("provider reached while fenced")
	}
	b.Mark(t, b.uid, fields{"wipe_status": "cancelled"})
	b.call(t, "POST", "/v1/initial-message", "", 200)
}
