package main

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A failed publication logs its cause and size, and nothing that identifies the session or its text.
func TestPublicationFailureLogNamesCauseAndSizeOnly(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	p := recordPublisher{logger: slog.New(slog.NewTextHandler(&out, nil))}
	p.logFailure(&sessionstore.FlushError{Kind: "native_record", Protection: "enhanced", NeverFlushed: true, Chunks: 1733, ResultBytes: 4646912, Lag: 402,
		Err: fmt.Errorf("users/private-owner/conversations/private-id said private words: %w", &docstore.DocumentSizeError{})})
	line := out.String()
	for _, want := range []string{"go_batch_publication_failed", "cause=size", "size_limit=document_1048576", "kind=native_record", "protection=enhanced", "never_flushed=true", "chunks=1733", "result_bytes=4646912", "revision_lag=402"} {
		if !strings.Contains(line, want) {
			t.Fatalf("log line %q lacks %q", line, want)
		}
	}
	if strings.Contains(line, "private") {
		t.Fatalf("log line leaks the error text: %q", line)
	}
}

func TestPublicationFieldLimit(t *testing.T) {
	var out bytes.Buffer
	p := recordPublisher{logger: slog.New(slog.NewTextHandler(&out, nil))}
	p.logFailure(fmt.Errorf("private path: %w", docstore.ErrFieldSize))
	if line := out.String(); !strings.Contains(line, "cause=size") || !strings.Contains(line, "size_limit=field_1048487") || strings.Contains(line, "private") {
		t.Fatal(line)
	}
	out.Reset()
	p.logFailure(fmt.Errorf("private size error"))
	if strings.Contains(out.String(), "size_limit=") {
		t.Fatal(out.String())
	}
}

func TestPublicationSizeCacheCountsDistinctSessions(t *testing.T) {
	p := recordPublisher{publicationSchedule: newPublicationSchedule(prometheus.NewRegistry())}
	now := time.Now()
	row := sessionprivacy.PublicationCandidate{UID: "a", ID: "one", Since: now, Revision: 1}
	for range 3 {
		p.failed(row, &sessionstore.FlushError{Kind: "native_record", NeverFlushed: true, Err: &docstore.DocumentSizeError{}}, now)
		row.Revision++
		if hold, ok := p.hold(row); !ok || hold.size != nativeUnsaved {
			t.Fatal("new words cleared the size hold or changed its classification")
		}
	}
	row.ID = "two"
	p.failed(row, &docstore.DocumentSizeError{}, now)
	check := func(at time.Time, kind, never string, want float64) {
		t.Helper()
		p.sweep(at)
		metric := &dto.Metric{}
		if err := p.sizeSessions.WithLabelValues(kind, never).Write(metric); err != nil || metric.GetGauge().GetValue() != want {
			t.Fatal(err, metric)
		}
	}
	check(now, "native_record", "true", 1)
	check(now, "unknown", "unknown", 1)
	p.failed(row, &sessionstore.FlushError{Kind: "external_upload", Err: docstore.ErrFieldSize}, now)
	check(now, "unknown", "unknown", 0)
	check(now, "other", "false", 1)
	p.failed(row, fmt.Errorf("temporary"), now)
	check(now, "other", "false", 0)
	check(now, "native_record", "true", 1)
	check(now.Add(publicationForget+publicationRetryMax+time.Second), "native_record", "true", 0)
}

func TestPublicationLocalLimitsAreNotFirestoreRejections(t *testing.T) {
	for marker, limit := range map[error]string{batchconv.ErrPartsPreparation: "multipart_prepare", batchconv.ErrPartsBudget: "multipart_budget"} {
		var out bytes.Buffer
		p := recordPublisher{logger: slog.New(slog.NewTextHandler(&out, nil))}
		p.logFailure(&sessionstore.FlushError{Err: errors.Join(marker, fmt.Errorf("private path"), &docstore.DocumentSizeError{})})
		line := out.String()
		if !strings.Contains(line, "cause=size") || !strings.Contains(line, "size_limit="+limit) || strings.Contains(line, "document_1048576") || strings.Contains(line, "private") {
			t.Fatal(line)
		}
	}
}
