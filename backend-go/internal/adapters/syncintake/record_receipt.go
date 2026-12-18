package syncintake

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const schema = "record_wal_handoff_v1"

func (r *recordView) owns(m row) bool {
	return m["owner_id"] == r.uid && m["conversation_id"] == r.cid && m["privacy_generation"] == r.generation
}

func (r *recordView) duplicate(tx *docstore.Tx, b api.Batch, now time.Time) api.RecordAnswer {
	missing := wait("receipt_status_missing")
	t := r.target
	finished := field[time.Time](t, "finished_at")
	if finished.IsZero() || !r.closed() || t["status"] != "completed" || t["wal_duplicate_settled_v1"] != true ||
		t["private_cloud_sync_enabled"] != true || denied(t, "record_audio_partial", "record_upload_failed", "record_wal_handoff_present") ||
		t["record_upload_sessions"] != nil || len(b.Headers["X-Omi-Capture-Evidence"]) != 0 {
		return missing
	}
	binding, err := pythonJSON([]any{t["record_upload_revision"], pythonTime(finished, "T"), t["source"], b.Device, field[row](t, "external_data")["recording_session_id"], r.protection}, false)
	if err != nil {
		return missing
	}
	stored := field[row](r.prior, duplicateField)
	job := "bp_" + r.content
	expires := field[time.Time](r.prior, "expires_at")
	scope := field[string](stored, "scope")
	ids := field[[]any](stored, "file_ids")
	if !expires.After(now) || stored["privacy_generation"] != r.generation || r.prior["job_id"] != job || r.prior["record_content_id"] != r.content ||
		!hexDigest(scope) || len(ids) != len(b.Files) || len(ids) == 0 || len(ids) > 20 {
		return missing
	}
	terminal, err := read(tx, intakes, "wal_duplicate_terminal_"+job)
	if err != nil {
		return wait("receipt_status_read_failed")
	}
	reply := field[row](terminal, "reply")
	if !r.owns(terminal) || terminal["kind"] != "wal_duplicate_terminal_v1" || terminal["binding"] != sha(binding) || terminal["scope"] != scope ||
		field[time.Time](terminal, "expires_at").Before(expires) || reply["status"] != "completed" || reply["job_id"] != job || reply["poll_after_ms"] != int64(0) {
		return missing
	}
	if !r.duplicateFiles(tx, ids, scope, expires) {
		return missing
	}
	n, ok := reply["total_segments"].(int64)
	if !ok {
		return missing
	}
	return r.completed(reply, n)
}

func hexDigest(s string) bool { return len(s) == 64 && strings.Trim(s, "0123456789abcdef") == "" }

func (r *recordView) duplicateFiles(tx *docstore.Tx, ids []any, scope string, expires time.Time) bool {
	seen := map[string]bool{}
	for _, v := range ids {
		id, ok := v.(string)
		if !ok || !hexDigest(id) || seen[id] {
			return false
		}
		seen[id] = true
		if held, err := read(tx, intakes, "wal_file_"+id); err != nil || held != nil {
			return false
		}
		receipt, err := read(tx, intakes, "wal_duplicate_"+id)
		if err != nil || !r.owns(receipt) || receipt["kind"] != duplicateField || receipt["scope"] != scope || field[time.Time](receipt, "expires_at").Before(expires) {
			return false
		}
	}
	return true
}

// inspect reconstructs the exact sorted inspect_files identity from the
// original bytes. Unstructured names use the strict PCM path instead.
func inspect(b api.Batch, raw [][]byte) ([]any, bool) {
	re := regexp.MustCompile(`^audio_[^_]+_(opus|pcm8|pcm16)_(8000|12000|16000|24000|48000)_1_(?:fs)?(80|160|320|480|640|960)_([0-9]+(?:\.[0-9]+)?)\.bin$`)
	var entries []any
	for i, f := range b.Files {
		m := re.FindStringSubmatch(f.Name)
		if m == nil {
			tokens := strings.Split(f.Name, "_")
			return nil, len(tokens) >= 7 && tokens[0] == "audio"
		}
		rate, e := strconv.Atoi(m[2])
		frame, err := strconv.Atoi(m[3])
		if e != nil || err != nil || len(f.Name) > 255 || f.Size > 16<<20 {
			return nil, true
		}
		count, samples := frames(raw[i], m[1], frame)
		if count == 0 {
			return nil, true
		}
		entries = append(entries, row{"name": f.Name, "size": f.Size, "sha256": f.SHA256, "codec": m[1], "sample_rate": rate, "channels": 1, "frame_size": frame,
			"capture_start": f.Timestamp, "frame_count": count, "sample_count": samples})
	}
	slices.SortFunc(entries, func(a, b any) int { return strings.Compare(entryName(a), entryName(b)) })
	return entries, true
}

func entryName(v any) string {
	m, ok := v.(row)
	if !ok {
		return ""
	}
	return field[string](m, "name")
}

func frames(data []byte, codec string, frame int) (int, int) {
	count, samples := 0, 0
	for len(data) >= 4 {
		size := int(binary.LittleEndian.Uint32(data))
		data = data[4:]
		if size < 1 || size > len(data) || count >= 200000 {
			return 0, 0
		}
		n := frame
		switch codec {
		case "pcm8":
			n = size
		case "pcm16":
			if size%2 != 0 {
				return 0, 0
			}
			n = size / 2
		}
		if n > frame {
			return 0, 0
		}
		data = data[size:]
		count++
		samples += n
	}
	if len(data) != 0 {
		return 0, 0
	}
	return count, samples
}

func (s *Store) handoff(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte, r *recordView, entries []any) (api.RecordAnswer, bool) {
	data, err := pythonJSON([]any{schema, r.uid, r.cid, entries}, false)
	if err != nil {
		return wait("coverage_check_failed"), true
	}
	id := "bp_wh_" + sha(data)
	var held row
	err = s.Docs.FencedRead(ctx, c, r.uid, func(tx *docstore.Tx) error {
		if e := r.recheck(tx, b); e != nil {
			return e
		}
		var e error
		held, e = read(tx, intakes, id)
		return e
	})
	if err != nil {
		return wait("receipt_status_read_failed"), true
	}
	if held == nil {
		return wait(unproven), false
	}
	if !r.validBundle(held, id, entries) {
		return wait(unproven), true
	}
	if number(held["settled_at"]) > 0 {
		return api.RecordAnswer{Covered: true}, true
	}
	if !s.Waits.settle {
		return api.RecordAnswer{Status: api.Status{JobID: id, State: "processing", Files: len(entries), Poll: new(300000), Lane: "backfill"}}, true
	}
	return s.compare(ctx, c, b, raw, r, id), true
}

func (r *recordView) validBundle(m row, id string, entries []any) bool {
	if !r.owns(m) || m["schema"] != schema || m["version"] != int64(1) || m["state"] != "accepted" || m["kind"] != "record_wal_bundle" ||
		m["job_id"] != id || m["data_protection_level"] != r.protection || m["client_device_id"] != r.target["client_device_id"] || m["source"] != r.target["source"] ||
		r.target["record_wal_handoff_present"] != true || r.target["private_cloud_sync_enabled"] != true || r.target["wal_duplicate_settled_v1"] == true {
		return false
	}
	files := field[[]any](m, "files")
	if len(files) != len(entries) || len(files) == 0 {
		return false
	}
	for i, v := range files {
		f, ok := v.(row)
		entry, valid := entries[i].(row)
		identity, err := pythonJSON([]any{schema, r.uid, r.cid, r.generation, entry}, false)
		if !ok || !valid || err != nil || f["file_id"] != sha(identity) || !r.validOriginal(field[row](f, "receipt"), entry, sha(identity)) {
			return false
		}
	}
	return true
}

func sameReceipt(doc, entry row) bool {
	a, err := json.Marshal(doc["receipt"])
	b, e := json.Marshal(entry["receipt"])
	return err == nil && e == nil && bytes.Equal(a, b)
}

func (r *recordView) validOriginal(receipt, entry row, id string) bool {
	generation, err := strconv.ParseInt(field[string](receipt, "generation"), 10, 64)
	uri := field[string](receipt, "uri")
	bucket, path, ok := strings.Cut(strings.TrimPrefix(uri, "gs://"), "/")
	suffix := ".bin"
	if r.protection == "enhanced" {
		suffix += ".enc"
	}
	expected := "record-wal/" + r.uid + "/" + r.cid + "/" + id + "/" + field[string](entry, "sha256") + suffix + "#" + strconv.FormatInt(generation, 10)
	return strings.HasPrefix(uri, "gs://") && ok && bucket != "" && path == expected && err == nil && generation > 0 && receipt["file_id"] == id && receipt["name"] == entry["name"] && receipt["sha256"] == entry["sha256"] &&
		receipt["size"] == int64(field[int](entry, "size")) && field[string](receipt, "crc32c") != "" && number(receipt["stored_size"]) > 0
}

func (s *Store) settle(tx *docstore.Tx, r *recordView, id string, entries []any) error {
	held, err := read(tx, intakes, id)
	if err != nil || !r.validBundle(held, id, entries) {
		return api.ErrUnavailable
	}
	if number(held["settled_at"]) > 0 {
		return nil
	}
	now := float64(s.Clock.Now().UnixMicro()) / 1e6
	updates := map[string]row{}
	var charge, files int64
	for _, entry := range field[[]any](held, "files") {
		f, ok := entry.(row)
		if !ok {
			return api.ErrUnavailable
		}
		key := "wal_file_" + field[string](f, "file_id")
		doc, e := read(tx, intakes, key)
		if e != nil || !r.owns(doc) || doc["kind"] != "record_wal_file" || doc["file_id"] != f["file_id"] || doc["schema"] != schema || doc["version"] != int64(1) || !sameReceipt(doc, f) {
			return api.ErrUnavailable
		}
		obligation := field[row](doc, "obligation")
		if obligation["state"] == "settled" {
			continue
		}
		if obligation["state"] != "pending" {
			return api.ErrUnavailable
		}
		if n, present := doc["quota_bytes"]; present {
			amount, ok := n.(int64)
			if !ok || amount <= 0 || amount != field[int64](field[row](f, "receipt"), "size")+32 {
				return api.ErrUnavailable
			}
			charge += amount
			files++
		}
		delete(doc, "outbox")
		delete(doc, "wal_pending_since")
		delete(doc, "quota_bytes")
		obligation["state"], obligation["settled_at"], obligation["settlement"] = "settled", now, "record_envelope_v2"
		updates[key] = doc
	}
	if err = releaseLedgers(tx, r.uid, updates, charge, files); err != nil {
		return err
	}
	held["settled_at"], held["settlement"] = now, "record_envelope_v2"
	updates[id] = held
	return writeSettlement(tx, updates)
}

func release(m row, charge, files int64) bool {
	n, ok := m["bytes"].(int64)
	count, valid := m["files"].(int64)
	if !ok || !valid || m["schema"] != "record_wal_capacity_v1" || n < charge || count < files || (count == files) != (n == charge) {
		return false
	}
	m["bytes"], m["files"] = n-charge, count-files
	return true
}

func writeSettlement(tx *docstore.Tx, updates map[string]row) error {
	for id, m := range updates {
		ref, err := docstore.Doc(intakes, id)
		if err != nil {
			return err
		}
		if m["schema"] == "record_wal_capacity_v1" && m["files"] == int64(0) {
			err = tx.Delete(ref)
		} else {
			err = tx.Set(ref, m)
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func releaseLedgers(tx *docstore.Tx, uid string, updates map[string]row, charge, files int64) error {
	if files > 0 {
		for _, key := range []string{"wal_capacity_global_v1", "wal_capacity_owner_" + sha(uid)} {
			ledger, e := read(tx, intakes, key)
			if e != nil || !release(ledger, charge, files) {
				return api.ErrUnavailable
			}
			updates[key] = ledger
		}
	}
	return nil
}
