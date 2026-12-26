package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	firestoreadmin "google.golang.org/api/firestore/v1"
	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	ops "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func testRetention(t *testing.T, b docstoretest.Bench, path string) ops.Retention {
	t.Helper()
	if !strings.HasPrefix(path, "retention/") {
		return ops.Retention{}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasSuffix(path, "conversation=backup") && strings.Contains(r.URL.Path, "/databases/") {
			http.Error(w, "fixture", http.StatusForbidden)
			return
		}
		serveMetadata(w, r)
	}))
	t.Cleanup(server.Close)
	options := []option.ClientOption{option.WithEndpoint(server.URL + "/"), option.WithoutAuthentication()}
	objects, err := storage.NewService(t.Context(), options...)
	if err != nil {
		t.Fatal(err)
	}
	backups, err := firestoreadmin.NewService(t.Context(), options...)
	if err != nil {
		t.Fatal(err)
	}
	return ops.Retention{DB: b.Store, Objects: objects, Backups: backups, Database: "projects/demo-support-roles/databases/(default)", Archive: "archive", Regional: "regional", Derived: "derived", Recordings: "recordings"}
}

func serveMetadata(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	send := func(data any) {
		if err := json.NewEncoder(w).Encode(data); err != nil {
			http.Error(w, "encoding", http.StatusInternalServerError)
		}
	}
	if strings.HasSuffix(r.URL.Path, "/backupSchedules") {
		send(map[string]any{"backupSchedules": []map[string]any{{"name": "weekly", "retention": "1209600s", "weeklyRecurrence": map[string]any{"day": "MONDAY"}}, {"name": "daily", "retention": "86400s"}}})
		return
	}
	if strings.Contains(r.URL.Path, "/databases/") {
		send(map[string]any{"pointInTimeRecoveryEnablement": "POINT_IN_TIME_RECOVERY_ENABLED", "versionRetentionPeriod": "604800s", "earliestVersionTime": "2025-12-01T00:00:00Z"})
		return
	}
	q := r.URL.Query()
	prefix := q.Get("prefix")
	soft := q.Get("softDeleted") == "true"
	if strings.Contains(prefix, "/error/") || soft && strings.Contains(prefix, "/unavailable/") {
		w.WriteHeader(http.StatusForbidden)
		send(map[string]any{"error": map[string]any{"code": 403, "message": "fixture"}})
		return
	}
	if prefix == "" || soft == (q.Get("versions") == "true") {
		http.Error(w, "invalid listing", http.StatusBadRequest)
		return
	}
	var items []map[string]string
	if prefix == "chunks/target/media/" {
		if soft {
			items = []map[string]string{{"size": "11", "softDeleteTime": "2026-01-05T00:00:00Z", "hardDeleteTime": "2026-01-12T00:00:00Z"}}
		} else {
			items = []map[string]string{{"size": "5", "timeCreated": "2026-01-02T00:00:00Z"}, {"size": "10", "timeCreated": "2026-01-01T00:00:00Z", "timeDeleted": "2026-01-02T00:00:00Z"}}
		}
	}
	send(map[string]any{"items": items})
}
