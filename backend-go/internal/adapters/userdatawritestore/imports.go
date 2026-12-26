package userdatawritestore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func runKey(uid, source string, f doc) string {
	if id := str(f["import_run_id"]); id != "" {
		if regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,149}$").MatchString(id) {
			return id
		}
		return stable("memory-import-client-document-id|" + uid + "|" + id)
	}
	return stable(strings.Join([]string{"memory-import-run", uid, source, str(f["source_account_hash"]), str(f["importer_version"])}, "|"))
}

func contentHash(item doc) string {
	if h := str(item["content_hash"]); h != "" {
		return h
	}
	var body strings.Builder
	for _, field := range []string{"title", "snippet", "content"} {
		if v := str(item[field]); v != "" {
			body.WriteString(v)
			body.WriteByte(0)
		}
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(body.String())))
}

func (s Store) ingest(ctx context.Context, call apix.Call, c command) (doc, error) {
	uid := call.Tenant()
	source := marker(str(c.Fields["source_type"]))
	if c.Fields["importer_version"] == nil && str(c.Fields["import_run_id"]) == "" {
		return nil, errors.New("missing version for import run ID")
	}
	runID := runKey(uid, source, c.Fields)
	instant := s.Clock.Now().UTC().Truncate(time.Microsecond)
	layout := "2006-01-02T15:04:05"
	if instant.Nanosecond() != 0 {
		layout += ".000000"
	}
	stamp := instant.Format(layout)
	created := 0
	for _, item := range c.Items {
		meta := object(item["metadata"])
		if _, err := metadataValue(meta); err != nil {
			return nil, err
		}
		hash := contentHash(item)
		key := stable(strings.Join([]string{"memory-import-artifact", uid, source, str(c.Fields["source_account_hash"]), str(item["external_id"]), hash}, "|"))
		d := doc{"artifact_id": key, "uid": uid, "run_id": runID, "source_type": source, "content_hash": hash, "captured_at": stamp + "Z", "created_at": stamp + "Z", "updated_at": stamp + "Z", "source_state": "active", "redaction_status": "title_snippet_only", "redacted_body": nil, "metadata": meta, "sensitivity_labels": []string{}}
		for k := range strings.FieldsSeq("external_id title snippet occurred_at client_device_id") {
			d[k] = item[k]
		}
		if s.StoreFullBody {
			d["redacted_body"], d["redaction_status"] = item["content"], "importer_full_excerpt"
		}
		fresh, err := s.saveArtifact(ctx, call, d, stamp+"+00:00")
		if err != nil {
			return nil, err
		}
		if fresh {
			created++
		}
	}
	dup := len(c.Items) - created
	now := stamp + "+00:00"
	run := doc{"run_id": runID, "uid": uid, "source_type": source, "source_account_hash": c.Fields["source_account_hash"], "importer_version": c.Fields["importer_version"], "extractor_version": c.Fields["extractor_version"], "status": "received", "artifact_count": 0, "deduped_count": 0, "candidate_count": 0, "accepted_count": 0, "promoted_count": 0, "started_at": now, "updated_at": now, "completed_at": nil, "last_error": nil}
	if err := s.saveRun(ctx, call, run, created, dup); err != nil {
		return nil, err
	}
	return doc{"run_id": runID, "status": "received", "artifacts_received": len(c.Items), "artifacts_created": created, "artifacts_deduped": dup, "candidates_created": 0}, nil
}

func (s Store) saveArtifact(ctx context.Context, call apix.Call, d doc, now string) (bool, error) {
	uid := call.Tenant()
	ref, err := docstore.Doc("users", uid, "memory_import_artifacts", str(d["artifact_id"]))
	if err != nil {
		return false, err
	}
	err = s.Docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error { return tx.Create(ref, d) })
	if !errors.Is(err, docstore.ErrExists) {
		return err == nil, err
	}
	return false, s.Docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		return tx.Merge(ref, doc{"run_id": d["run_id"], "source_state": "active", "updated_at": now})
	})
}

func (s Store) saveRun(ctx context.Context, call apix.Call, run doc, created, dup int) error {
	uid := call.Tenant()
	ref, err := docstore.Doc("users", uid, "memory_import_runs", str(run["run_id"]))
	if err != nil {
		return err
	}
	err = s.Docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error { return tx.Create(ref, run) })
	if err != nil && !errors.Is(err, docstore.ErrExists) {
		return err
	}
	return s.Docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		if err := tx.IncrementCounters(ref, doc{"artifact_count": int64(created), "deduped_count": int64(dup)}); err != nil {
			return err
		}
		return tx.Merge(ref, doc{"updated_at": run["updated_at"]})
	})
}

func str(v any) string {
	if x, valid := v.(string); valid {
		return x
	}
	return ""
}
func number(v any) int64 {
	if x, valid := v.(int64); valid {
		return x
	}
	return 0
}
func object(v any) doc {
	x, valid := v.(doc)
	if !valid || x == nil {
		return doc{}
	}
	return x
}
func marker(s string) string {
	return strings.Join(strings.Fields(strings.ReplaceAll(cases.Lower(language.Und).String(s), "-", "_")), "_")
}

// Keep Firestore integers distinct from doubles. An overflow aborts this
// artifact without rolling back earlier creates in the same request.
func metadataValue(raw any) (any, error) {
	var err error
	switch v := raw.(type) {
	case json.Number:
		if strings.ContainsAny(v.String(), ".eE") {
			return v.Float64()
		}
		return v.Int64()
	case doc:
		for key, value := range v {
			v[key], err = metadataValue(value)
			if err != nil {
				return nil, err
			}
		}
	case []any:
		for i, value := range v {
			v[i], err = metadataValue(value)
			if err != nil {
				return nil, err
			}
		}
	}
	return raw, nil
}
