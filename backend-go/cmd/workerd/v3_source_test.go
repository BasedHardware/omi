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
