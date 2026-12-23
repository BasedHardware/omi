package main

import (
	"context"
	"errors"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestV3SourceRetryAcknowledgesOnlyCommittedNotice(t *testing.T) {
	calls := 0
	h := conversationDelete(func(_ context.Context, uid, conversation string) error {
		calls++
		if uid != "synthetic" || conversation != "source" {
			t.Fatal("owner changed")
		}
		if calls == 1 {
			return errors.New("busy")
		}
		return nil
	})
	for _, want := range []int{503, 204} {
		body := fmt.Sprintf(`{"uid":"synthetic","conversation_id":"source","version":%d}`, batchComputeVersion)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest("POST", sessionPrivacyPath+"/v3-source-delete", strings.NewReader(body)))
		if w.Code != want {
			t.Fatalf("got %d, want %d", w.Code, want)
		}
	}
}

func TestV3SourceLateInitializationNoticeIsDeferred(t *testing.T) {
	f, _ := closedUpload(t, true)
	ctx := t.Context()
	p := sessionPurger{queue: f.queue, docs: f.db.Store}
	for _, source := range []bool{false, true} {
		_, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("recording").Set(ctx, map[string]any{"v3_source_notice": source})
		if err != nil {
			t.Fatal(err)
		}
		pending, err := p.awaitSource(ctx, f.uid, "recording")
		if err != nil || pending != source {
			t.Fatalf("source %t pending %t: %v", source, pending, err)
		}
	}
}
