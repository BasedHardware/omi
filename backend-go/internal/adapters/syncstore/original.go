package syncstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"maps"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Download opens a single rendition. The caller owns the body through the
// streaming deadline, including on an unsatisfiable range.
func (a Artifacts) Download(ctx context.Context, c apix.Call, id, name string, legacy bool) (io.ReadCloser, int64, error) {
	if err := c.Err(); err != nil {
		return nil, 0, err
	}
	stream, cancel := context.WithCancel(apix.StreamContext(ctx))
	disarm := context.AfterFunc(ctx, cancel)
	defer disarm()
	resp, err := a.Objects.Get(a.Bucket, rendition(c.Tenant(), id, name, legacy)).Context(stream).Download()
	if err != nil {
		cancel()
		if gcsCode(err, http.StatusNotFound) {
			return nil, 0, nil
		}
		return nil, 0, err
	}
	if resp.ContentLength < 0 {
		defer cancel()
		data, err := readAudio(resp, playback.Limit)
		if err != nil {
			return nil, 0, err
		}
		return io.NopCloser(bytes.NewReader(data)), int64(len(data)), nil
	}
	return &renditionBody{resp.Body, cancel}, resp.ContentLength, nil
}

type renditionBody struct {
	io.ReadCloser
	cancel context.CancelFunc
}

func (b *renditionBody) Close() error {
	defer b.cancel()
	return b.ReadCloser.Close()
}

func readAudio(resp *http.Response, limit int64) ([]byte, error) {
	data, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if closeErr := resp.Body.Close(); closeErr != nil || err != nil || int64(len(data)) > limit {
		return nil, playback.ErrInvalid
	}
	return data, nil
}

// Originals binds a retained WAL read to its intake namespace and storage destinations.
type Originals struct {
	Artifacts
	Stage, Regional string
	Codec           crypt.Codec
	Decode          func([]byte) ([]byte, error)
}

type record = map[string]any

const originalSchema = "signed_rollover_original_v1"

var reservation = regexp.MustCompile("^[0-9a-f]{32}$")
var digest = regexp.MustCompile("^[0-9a-f]{64}$")

func value(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func sameValue(a, b any) bool {
	left, e := PlaybackJSON(a)
	right, err := PlaybackJSON(b)
	return e == nil && err == nil && bytes.Equal(left, right)
}

// Read checks the same receipt before and after generation-pinned verification.
func (a Originals) Read(ctx context.Context, c apix.Call, id, job string) ([]byte, error) {
	first, err := a.authorize(ctx, c, id, job)
	if err != nil || len(first) == 0 {
		return nil, err
	}
	pcm, err := a.verify(ctx, first)
	if err != nil || len(pcm) == 0 {
		return nil, synchttp.ErrPrivacyBlocked
	}
	last, err := a.authorize(ctx, c, id, job)
	if err != nil || !sameValue(first, last) {
		return nil, err
	}
	return pcm, nil
}

func (a Originals) authorize(ctx context.Context, c apix.Call, id, job string) (record, error) {
	uid := c.Tenant()
	var checked record
	err := a.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		checked = nil
		r, ok, err := readReceiptRow(tx, "batch_pipeline_"+a.Stage+"_intakes", job)
		if err != nil || !ok || !originalIdentity(r, uid, id, job) {
			return err
		}
		if err = originalAccount(tx, uid, r); err != nil {
			return err
		}
		first, cid := value(r["first_conversation_id"]), value(r["conversation_id"])
		var row record
		for _, key := range slices.Compact([]string{first, cid}) {
			if !originalPathPart(key) {
				return nil
			}
			row, ok, err = readConversation(tx, uid, key)
			if err != nil || !ok || wrongRecording(row, r) {
				return err
			}
		}
		card, err := originalCard(tx, uid, cid, id, row)
		if err != nil || len(card) == 0 || card["id"] != id || !synchttp.HasOriginal(card, job, false) || !synchttp.HasOriginal(row, job, true) {
			return err
		}
		if !originalBinding(row, r) {
			return nil
		}
		checked = r
		return nil
	})
	if errors.Is(err, synchttp.ErrPrivacyBlocked) {
		return record{}, nil
	}
	return checked, err
}

func wrongRecording(row, r record) bool {
	return synchttp.OriginalBlocked(row) || row["record_lane_owner"] != "batch_live_v1" || recordingDenied(row) || !sameValue(row["source"], r["source"]) || !sameValue(row["client_device_id"], r["client_device_id"])
}

func originalIdentity(r record, uid, id, job string) bool {
	if r["owner_id"] != uid || r["state"] != "accepted" || r["original_card_id"] != id || r["version"] != int64(1) || r["kind"] != "record_wal_file" || r["job_id"] != job || !truth(r["settled_at"]) || !truth(r["receipt"]) {
		return false
	}
	for _, key := range []string{"schema", "purpose", "settlement"} {
		if r[key] != originalSchema {
			return false
		}
	}
	entry := originalEntry(r)
	if len(entry) == 0 {
		return false
	}
	raw, err := playbackValue([]any{originalSchema, uid, r["conversation_id"], r["privacy_generation"], entry}).Encode(pushd.JSONStyle{SortKeys: true, Compact: true})
	key := fmt.Sprintf("%x", sha256.Sum256(raw))
	return err == nil && r["file_id"] == key && job == "bp_wh_"+key
}

func originalAccount(tx *docstore.Tx, uid string, r record) error {
	privacy, _, err := readReceiptRow(tx, "batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
	if err != nil {
		return err
	}
	gen, exists := privacy["generation"]
	if !exists {
		gen = int64(0)
	}
	if truth(privacy["blocked"]) || truth(privacy["purging"]) || !sameValue(gen, r["privacy_generation"]) {
		return synchttp.ErrPrivacyBlocked
	}
	user, ok, err := readReceiptRow(tx, "users", uid)
	if err != nil {
		return err
	}
	enabled, set := user["private_cloud_sync_enabled"]
	level, exists := user["data_protection_level"]
	if !exists {
		level = "enhanced"
	}
	if !ok || set && !truth(enabled) || user["migration_status"] != nil || level != "enhanced" && level != "standard" || r["data_protection_level"] != level {
		return synchttp.ErrPrivacyBlocked
	}
	return nil
}

func originalCard(tx *docstore.Tx, uid, cid, id string, row record) (record, error) {
	if !truth(row["recording"]) {
		if truth(row["home_hidden"]) || truth(row["v3_derived"]) || truth(row["claims"]) {
			return record{}, nil
		}
		return row, nil
	}
	claims, valid := row["claims"].([]any)
	if !valid || len(claims) == 0 || id == cid {
		return record{}, nil
	}
	for _, v := range claims {
		claim, isClaim := v.(record)
		if !isClaim || claim["conversation_id"] != id {
			return record{}, nil
		}
	}
	card, ok, err := readConversation(tx, uid, id)
	ids, valid := card["v3_recording_ids"].([]any)
	if err != nil || !ok || !valid || synchttp.OriginalBlocked(card) || truth(card["recording"]) || truth(card["home_hidden"]) || card["v3_derived"] != true || card["status"] != "completed" || !slices.Contains(ids, any(cid)) {
		return nil, err
	}
	pieces, valid := card["recording_pieces"].([]any)
	if !valid {
		return record{}, nil
	}
	for _, v := range pieces {
		piece, valid := v.(record)
		if valid && piece["recording_id"] == cid {
			return card, nil
		}
	}
	return record{}, nil
}

func (a Originals) verify(ctx context.Context, r record) ([]byte, error) {
	entry := originalEntry(r)
	uid, cid, key := value(r["owner_id"]), value(r["conversation_id"]), value(r["file_id"])
	bucket, res, sha := value(r["archive_bucket"]), value(r["reservation_id"]), value(entry["sha256"])
	size, valid := entry["size"].(int64)
	encrypted := r["data_protection_level"] == "enhanced"
	if !valid || bucket == "" || bucket != a.Bucket && bucket != a.Regional || !reservation.MatchString(res) || !digest.MatchString(sha) || !digest.MatchString(key) || !originalPathPart(uid) || entry["codec"] != "opus" || size <= 0 || size > 16<<20 {
		return nil, playback.ErrInvalid
	}
	path := strings.Join([]string{"record-wal", uid, cid, key, res, sha + ".bin"}, "/")
	if encrypted {
		path += ".enc"
	}
	obj, err := a.Objects.Get(bucket, path).Context(ctx).Do()
	if err != nil || obj.Generation <= 0 || obj.Size == 0 || obj.Size > uint64(size+65536) || obj.Crc32c == "" {
		return nil, playback.ErrInvalid
	}
	if !originalMetadata(obj.Metadata, cid, key, sha, size, encrypted) {
		return nil, playback.ErrInvalid
	}
	existing, valid := r["receipt"].(record)
	stored, ok := existing["stored_size"].(int64)
	generation := strconv.FormatInt(obj.Generation, 10)
	if !valid || !ok || stored <= 0 || existing["generation"] != generation || uint64(stored) != obj.Size {
		return nil, playback.ErrInvalid
	}
	resp, err := a.Objects.Get(bucket, path).IfGenerationMatch(obj.Generation).Context(ctx).Download()
	if err != nil {
		return nil, err
	}
	storedBytes, err := readAudio(resp, stored)
	if err != nil || int64(len(storedBytes)) != stored {
		return nil, playback.ErrInvalid
	}
	data, err := a.plainWAL(storedBytes, uid, sha, obj.Crc32c, size, encrypted)
	if err != nil {
		return nil, err
	}
	pcm, err := a.Decode(data)
	samples, valid := entry["sample_count"].(int64)
	if !valid || err != nil || len(pcm) == 0 || int64(len(pcm)/2) != samples {
		return nil, playback.ErrInvalid
	}
	live, err := a.Objects.Get(bucket, path).Context(ctx).Do()
	if err != nil || live.Generation != obj.Generation || !maps.Equal(live.Metadata, obj.Metadata) {
		return nil, playback.ErrInvalid
	}
	uri := "gs://" + bucket + "/" + path + "#" + generation
	receipt := record{"file_id": key, "name": entry["name"], "size": size, "sha256": sha, "generation": generation, "stored_size": stored, "crc32c": obj.Crc32c, "uri": uri}
	if !sameValue(receipt, existing) || r["uri"] != uri {
		return nil, playback.ErrInvalid
	}
	return pcm, nil
}

func (a Originals) plainWAL(data []byte, uid, sha, crc string, size int64, encrypted bool) ([]byte, error) {
	sum := crc32.Checksum(data, crc32.MakeTable(crc32.Castagnoli))
	if base64.StdEncoding.EncodeToString(binary.BigEndian.AppendUint32(nil, sum)) != crc {
		return nil, playback.ErrInvalid
	}
	if encrypted {
		plain, n, e := a.Codec.OpenAudioChunk(uid, data)
		if e != nil || n != len(data) {
			return nil, playback.ErrInvalid
		}
		data = plain
	}
	if int64(len(data)) != size || fmt.Sprintf("%x", sha256.Sum256(data)) != sha {
		return nil, playback.ErrInvalid
	}
	return data, nil
}

func originalBinding(row, r record) bool {
	binding, valid := row["external_data"].(record)
	if !valid && truth(row["external_data"]) {
		return false
	}
	if !sameValue(binding["recording_session_id"], r["recording_session_id"]) || !sameValue(binding["recording_origin_id"], r["recording_origin_id"]) || !sameValue(row["record_upload_revision"], r["upload_revision"]) {
		return false
	}
	return true
}

func originalMetadata(metadata map[string]string, cid, key, sha string, size int64, encrypted bool) bool {
	meta := map[string]string{"custody_schema": "audio_custody_v1", "conversation_id": cid, "format": "omi-wal-uint32le-opus-v1", "wal_file_id": key, "wal_size": strconv.FormatInt(size, 10), "sha256": sha, "codec": "opus", "sample_rate": "16000", "channels": "1", "encrypted": strconv.FormatBool(encrypted)}
	for k, v := range meta {
		if metadata[k] != v {
			return false
		}
	}
	return true
}

func originalPathPart(key string) bool { return validConversation(key) && key != "." && key != ".." }

func originalEntry(r record) record {
	if entries, ok := r["files"].([]any); ok && len(entries) == 1 {
		if entry, valid := entries[0].(record); valid {
			return entry
		}
	}
	return nil
}
