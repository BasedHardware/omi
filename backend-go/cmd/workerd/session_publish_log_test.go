package main

import (
	"bytes"
	"fmt"
	"log/slog"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A failed publication logs its cause and size, and nothing that identifies the session or its text.
func TestPublicationFailureLogNamesCauseAndSizeOnly(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	p := recordPublisher{logger: slog.New(slog.NewTextHandler(&out, nil))}
	p.logFailure(&sessionstore.FlushError{Chunks: 1733, ResultBytes: 4646912, Lag: 402,
		Err: fmt.Errorf("users/private-owner/conversations/private-id said private words: %w", &docstore.DocumentSizeError{})})
	line := out.String()
	for _, want := range []string{"go_batch_publication_failed", "cause=size", "chunks=1733", "result_bytes=4646912", "revision_lag=402"} {
		if !strings.Contains(line, want) {
			t.Fatalf("log line %q lacks %q", line, want)
		}
	}
	if strings.Contains(line, "private") {
		t.Fatalf("log line leaks the error text: %q", line)
	}
}
