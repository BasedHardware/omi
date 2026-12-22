package userdatawritestore

import (
	"crypto/sha256"
	"fmt"
	"regexp"
	"strings"
	"time"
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

func (m *mutation) ingest(c command) (doc, error) {
	const runs = "memory_import_runs"
	const artifacts = "memory_import_artifacts"
	source := marker(str(c.Fields["source_type"]))
	account := str(c.Fields["source_account_hash"])
	runID := runKey(m.uid, source, c.Fields)
	now := m.now.Format(time.RFC3339Nano)
	run, err := m.get(runs, runID)
	if err != nil {
		return nil, err
	}
	if run == nil {
		run = doc{"run_id": runID, "uid": m.uid, "status": "received", "source_type": source, "source_account_hash": account, "started_at": now,
			"importer_version": c.Fields["importer_version"], "extractor_version": c.Fields["extractor_version"], "candidate_count": 0, "promoted_count": 0, "accepted_count": 0}
	}
	pending := map[string]doc{}
	created := 0
	for _, item := range c.Items {
		hash := contentHash(item)
		key := stable(strings.Join([]string{"memory-import-artifact", m.uid, source, account, str(item["external_id"]), hash}, "|"))
		if pending[key] != nil {
			continue
		}
		d, getErr := m.get(artifacts, key)
		if getErr != nil {
			return nil, getErr
		}
		if d == nil {
			created++
			d = doc{"artifact_id": key, "uid": m.uid, "source_type": source, "content_hash": hash, "created_at": now, "captured_at": now, "redaction_status": "title_snippet_only", "metadata": object(item["metadata"]), "sensitivity_labels": []string{}}
			for k := range strings.FieldsSeq("external_id title snippet occurred_at client_device_id") {
				d[k] = item[k]
			}
		}
		d["run_id"], d["source_state"], d["updated_at"] = runID, "active", now
		pending[key] = d
	}
	for key, d := range pending {
		if err = m.save(artifacts, key, d, false); err != nil {
			return nil, err
		}
	}
	dup := len(c.Items) - created
	run["artifact_count"] = number(run["artifact_count"]) + int64(created)
	run["deduped_count"] = number(run["deduped_count"]) + int64(dup)
	run["updated_at"] = now
	if err = m.save(runs, runID, run, false); err != nil {
		return nil, err
	}
	return doc{"run_id": runID, "status": "received", "artifacts_received": len(c.Items), "artifacts_created": created, "artifacts_deduped": dup, "candidates_created": 0}, nil
}
