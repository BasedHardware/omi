package workstreamstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The Python partition journal chooses the namespace and makes in-flight
// calls visible to migration. Never guess a namespace for an invalid route.
type indexTicket struct {
	route, operation docstore.Ref
	token, namespace string
	entry            map[string]any
}

func routeDigest(index, uid string) (string, error) {
	// Python json.dumps([index, family, uid]) uses a space after each comma.
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	buf.WriteByte('[')
	for i, v := range []string{index, associationFamily, uid} {
		if i != 0 {
			buf.WriteString(", ")
		}
		if err := enc.Encode(v); err != nil {
			return "", err
		}
		buf.Truncate(buf.Len() - 1)
	}
	buf.WriteByte(']')
	return asciiDigest(buf.Bytes())
}

func (s Intents) admitIndex(ctx context.Context, c apix.Call, key string, remove bool) (indexTicket, error) {
	uid := c.Tenant()
	t, err := s.newTicket(uid)
	if err != nil {
		return t, err
	}
	scope := map[string]any{"affected_ids": []string{key}, "full_owner": false, "filter_digest": nil}
	hash, err := mutationHash(scope)
	if err != nil {
		return t, err
	}
	create, partitioned := !s.Index.probeEnabled(), false
	admit := func(tx *docstore.Tx) error {
		t.namespace = ""
		row, pending, e := s.indexRow(tx, t.route, uid, create, partitioned)
		if e != nil || row == nil {
			return e
		}
		// Create below enforces nonexistence atomically.
		if pending[t.token] != nil || len(pending) >= 128 {
			return errors.New("association operation busy")
		}
		ns, ok := row["primary_namespace"].(string)
		if !ok {
			return errors.New("invalid namespace")
		}
		t.namespace = ns
		revision := indexNumber(row, "revision")
		row["revision"] = revision + 1
		t.entry = map[string]any{"revision": revision + 1, "primary_namespace": t.namespace, "migration_token": row["migration_token"]}
		pending[t.token] = t.entry
		if e = tx.Set(t.route, row); e != nil {
			return e
		}
		op := maps.Clone(t.entry)
		maps.Copy(op, scope)
		kind, namespaces := "upsert", []string{t.namespace}
		if remove {
			kind, namespaces = "delete", []string{associationFamily, partitionNamespace(uid)}
		}
		maps.Copy(op, map[string]any{"status": "pending", "operation_kind": kind, "attempted_namespaces": namespaces, "scope_digest": hash})
		return tx.Create(t.operation, op)
	}
	err = s.docs.Fenced(ctx, c, uid, admit)
	if err == nil && t.namespace == "" {
		create = true
		if partitioned, err = s.probeOwner(ctx, c); err == nil {
			err = s.docs.Fenced(ctx, c, uid, admit)
		}
	}
	return t, err
}

func (s Intents) indexRow(tx *docstore.Tx, ref docstore.Ref, uid string, create, partitioned bool) (map[string]any, map[string]any, error) {
	var row map[string]any
	found, err := tx.Get(ref, &row)
	if err != nil {
		return nil, nil, err
	}
	if !found && !create {
		return nil, nil, nil
	}
	if !found {
		row = map[string]any{"uid": uid, "index_name": s.Index.IndexName, "family": associationFamily, "schema_version": int64(1),
			"mode": "legacy", "primary_namespace": associationFamily, "pending": map[string]any{}, "revision": int64(0), "latest_write_lsn": int64(0), "uncertain_count": int64(0), "unknown_freshness": true}
		if partitioned {
			row["mode"] = "partitioned"
			row["primary_namespace"] = partitionNamespace(uid)
			row["registration_source"] = "new_owner_probe"
		}
	}
	pending, ok := row["pending"].(map[string]any)
	if !ok || len(pending) > 128 || !validIndexRoute(row, uid, s.Index.IndexName) {
		return nil, nil, errors.New("invalid association route")
	}
	revision := indexNumber(row, "revision")
	for token, v := range pending {
		entry, valid := v.(map[string]any)
		n := indexNumber(entry, "revision")
		if !valid || !validIndexToken(token) || n < 1 || n > revision || entry["primary_namespace"] != row["primary_namespace"] || entry["migration_token"] != row["migration_token"] {
			return nil, nil, errors.New("invalid association operation")
		}
	}
	return row, pending, nil
}

func validIndexToken(v any) bool {
	token, ok := v.(string)
	return ok && len(token) > 0 && len(token) <= 64 && strings.Trim(token, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") == ""
}

func validIndexRoute(row map[string]any, uid, index string) bool {
	if row["uid"] != uid || row["schema_version"] != int64(1) || row["family"] != associationFamily || row["index_name"] != index {
		return false
	}
	for _, key := range []string{"revision", "latest_write_lsn", "uncertain_count"} {
		if n, ok := row[key].(int64); !ok || n < 0 {
			return false
		}
	}
	if _, ok := row["unknown_freshness"].(bool); !ok {
		return false
	}
	if token := row["migration_token"]; token != nil && !validIndexToken(token) {
		return false
	}
	primary := row["primary_namespace"]
	partition := partitionNamespace(uid)
	switch row["mode"] {
	case "legacy":
		return primary == associationFamily
	case "partitioned":
		return primary == partition
	case "copying":
		if !validIndexToken(row["migration_token"]) {
			return false
		}
		return primary == associationFamily && row["target_namespace"] == partition && row["target_mode"] == "partitioned" ||
			primary == partition && row["target_namespace"] == associationFamily && row["target_mode"] == "legacy"
	}
	return false
}

// The external write gate must be checked after admission and before IO.
func (s Intents) indexAllowed(ctx context.Context, c apix.Call) bool {
	uid := c.Tenant()
	ref, err := docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return false
	}
	return s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var gate map[string]any
		found, e := tx.Get(ref, &gate)
		if e != nil || !found {
			return e
		}
		if !gateClear(gate, uid, s.clock.Now()) {
			return errors.New("association write blocked")
		}
		return nil
	}) == nil
}

func gateClear(gate map[string]any, uid string, now time.Time) bool {
	if gate["schema_version"] != "legal_hold_deletion_gate.v1" || gate["uid"] != uid {
		return false
	}
	for _, k := range []string{"kind", "token"} {
		v, ok := gate[k].(string)
		if !ok || strings.TrimSpace(v) == "" {
			return false
		}
	}
	start, valid := gate["started_at"].(time.Time)
	end, expires := gate["expires_at"].(time.Time)
	if !valid || gate["expires_at"] != nil && !expires {
		return false
	}
	switch gate["state"] {
	case "completed", "failed":
		return true
	case "running":
		return gate["kind"] == "external_data_write" || gate["remote_inflight"] != true && (expires && !now.Before(end) || now.Sub(start) >= 6*time.Hour)
	}
	return false
}

// A failed settlement leaves the durable pending marker for reconciliation.
// Never reissue the provider call to repair a missing acknowledgement.
func (s Intents) finishIndex(ctx context.Context, c apix.Call, t indexTicket, uncertain bool, lsn int64, known bool) {
	uid := c.Tenant()
	if err := s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		row, pending, err := s.indexRow(tx, t.route, uid, false, false)
		if err != nil {
			return err
		}
		entry, ok := pending[t.token].(map[string]any)
		if !ok || !maps.Equal(entry, t.entry) {
			return errors.New("association ticket changed")
		}
		delete(pending, t.token)
		rev := indexNumber(row, "revision")
		row["revision"] = rev + 1
		if known {
			old := indexNumber(row, "latest_write_lsn")
			row["latest_write_lsn"] = max(old, lsn)
		} else {
			row["unknown_freshness"] = true
		}
		if uncertain {
			n := indexNumber(row, "uncertain_count")
			row["uncertain_count"] = n + 1
		}
		if err = tx.Set(t.route, row); err != nil {
			return err
		}
		if uncertain {
			return tx.Update(t.operation, map[string]any{"status": "uncertain"})
		}
		if t.entry["migration_token"] != nil {
			return tx.Update(t.operation, map[string]any{"status": "completed"})
		}
		return tx.Delete(t.operation)
	}); err != nil {
		return
	}
}

func indexNumber(row map[string]any, key string) int64 {
	n, ok := row[key].(int64)
	if !ok {
		return -1
	}
	return n
}

func partitionNamespace(uid string) string {
	return fmt.Sprintf("%s-p1-%02x", associationFamily, sha256.Sum256([]byte(uid))[3])
}

func (s Intents) newTicket(uid string) (indexTicket, error) {
	var t indexTicket
	digest, err := routeDigest(s.Index.IndexName, uid)
	if err != nil {
		return t, err
	}
	token, err := s.newID()
	if err != nil {
		return t, err
	}
	t.token = strings.ReplaceAll(token, "-", "")
	t.route, err = docstore.Doc("pinecone_partition_routes", digest)
	if err != nil {
		return t, err
	}
	t.operation, err = docstore.Doc("pinecone_partition_routes", digest, "operations", t.token)
	if err != nil {
		return t, err
	}
	return t, nil
}
