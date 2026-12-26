package heldwire

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf16"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type heldReader struct {
	docs              *docstore.Store
	objects           func() (*gcs.ObjectsService, error)
	codec             crypt.Codec
	bucket, namespace string
}

// NewReader binds held downloads to a batch namespace and its encrypted bucket.
func NewReader(docs *docstore.Store, objects func() (*gcs.ObjectsService, error), codec crypt.Codec, bucket, namespace string) func(context.Context, apix.Call, string) ([]byte, error) {
	return heldReader{docs, objects, codec, bucket, namespace}.read
}
func (h heldReader) read(ctx context.Context, c apix.Call, id string) ([]byte, error) {
	var job map[string]any
	uid := c.Tenant()
	err := h.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var e error
		job, e = Doc(tx, h.namespace+"_jobs", id)
		return e
	})
	if err != nil || job["owner_id"] != uid || job["state"] != "allowance_held" {
		return nil, err
	}
	for _, key := range []string{"capture_at", "duration_seconds", "priority", "audio_uri", "privacy_generation"} {
		if job[key] == nil {
			return nil, synchttp.ErrUnavailable
		}
	}
	if job["journal_generation"] != nil {
		return nil, synchttp.ErrUnavailable
	}
	level, err := h.authorize(ctx, c, job)
	if err != nil || level == "" {
		return nil, err
	}
	body, err := h.download(ctx, uid, id, level, job)
	if err != nil {
		return nil, err
	}
	current, err := h.authorize(ctx, c, job)
	if err != nil || current == "" {
		return nil, err
	}
	if current != level {
		return nil, synchttp.ErrUnavailable
	}
	if manifest, ok := bytes.CutPrefix(body, []byte("OMIRECORD1\n")); ok {
		wav, err := h.materialize(ctx, uid, job, manifest)
		if err != nil {
			return nil, err
		}
		approved, err := h.authorize(ctx, c, job)
		if err != nil || approved == "" {
			return nil, err
		}
		if approved != level {
			return nil, synchttp.ErrUnavailable
		}
		return wav, nil
	}
	return body, nil
}

func (h heldReader) authorize(ctx context.Context, c apix.Call, job map[string]any) (string, error) {
	uid := c.Tenant()
	var level string
	err := h.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		user, err := User(tx, uid, job["privacy_generation"])
		if err != nil {
			return err
		}
		allowed, err := heldSources(tx, uid, job, user)
		if !allowed || err != nil {
			return err
		}
		level = pollValue[string](user["data_protection_level"])
		if level == "" {
			level = "enhanced"
		}
		return nil
	})
	return level, err
}

func heldSources(tx *docstore.Tx, uid string, job, user map[string]any) (bool, error) {
	sources := []any{job["conversation_id"], job["capture_source_conversation_id"]}
	if extra := job["source_conversation_ids"]; extra != nil {
		ids, ok := extra.([]any)
		if !ok {
			return false, synchttp.ErrUnavailable
		}
		sources = append(sources, ids...)
	}
	visited := map[string]bool{}
	for _, source := range sources {
		if source == nil || source == "" {
			continue
		}
		cid, ok := source.(string)
		if !ok || len(cid) > 256 {
			return false, synchttp.ErrUnavailable
		}
		deleted, e := checkPollChain(tx, uid, cid, user, visited)
		if deleted || errors.Is(e, synchttp.ErrSyncDisabled) || errors.Is(e, synchttp.ErrPrivacyBlocked) {
			return false, nil
		}
		if e != nil {
			return false, e
		}
	}
	return true, nil
}

var heldObject = regexp.MustCompile(`^[0-9a-f]{32}\.enc$`)

func (h heldReader) download(ctx context.Context, uid, id, level string, job map[string]any) ([]byte, error) {
	prefix := fmt.Sprintf("batch-pipeline/%s/owners/%x/audio/%s/", h.namespace, sha256.Sum256([]byte(uid)), id)
	path, g, _ := strings.Cut(pollValue[string](job["audio_uri"]), "#")
	suffix, ok := strings.CutPrefix(path, "gs://"+h.bucket+"/"+prefix)
	gen, err := strconv.ParseInt(g, 10, 64)
	if !ok || !heldObject.MatchString(suffix) || err != nil || gen <= 0 || strconv.FormatInt(gen, 10) != g {
		return nil, synchttp.ErrUnavailable
	}
	objects, err := h.objects()
	if err != nil {
		return nil, err
	}
	get := func() *gcs.ObjectsGetCall {
		return objects.Get(h.bucket, prefix+suffix).Generation(gen).IfGenerationMatch(gen).Context(ctx)
	}
	meta, err := get().Do()
	const maxSize = 7200*32000 + 4096 + 34
	if err != nil || meta.Size == 0 || meta.Size > maxSize {
		return nil, synchttp.ErrUnavailable
	}
	res, err := get().Download()
	if err != nil {
		return nil, err
	}
	raw, err := io.ReadAll(io.LimitReader(res.Body, int64(meta.Size)+1))
	closeErr := res.Body.Close()
	sealed, valid := bytes.CutPrefix(raw, []byte("OMIBP1"))
	if err != nil || closeErr != nil || !valid || uint64(len(raw)) != meta.Size {
		return nil, synchttp.ErrUnavailable
	}
	aad, err := h.identity(uid, id, level, job)
	if err != nil {
		return nil, err
	}
	return h.codec.OpenBinaryAAD(uid, sealed, aad)
}

// ArtifactStore._aad uses sorted, ASCII-escaped JSON and preserves integer versus float clocks.
func (h heldReader) identity(uid, id, level string, job map[string]any) ([]byte, error) {
	identity := map[string]any{"namespace": h.namespace, "version": 1, "owner_id": uid, "segment_id": id, "unit_kind": "conversation", "conversation_id": job["conversation_id"], "kind": "audio", "protection": level, "privacy_generation": job["privacy_generation"], "audio_uri": ""}
	if v, ok := job["unit_kind"]; ok {
		identity["unit_kind"] = v
	}
	if Flag(job, "shadow") {
		identity["shadow"] = true
	}
	for _, k := range []string{"capture_at", "duration_seconds"} {
		v := job[k]
		if f, ok := v.(float64); ok {
			v = apix.Float(f)
		}
		identity[k] = v
	}
	return IdentityJSON(identity)
}

// IdentityJSON encodes authenticated data for batch artifacts.
func IdentityJSON(identity any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(identity); err != nil {
		return nil, err
	}
	var out bytes.Buffer
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, u := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, "\\u%04x", u)
		}
	}
	return out.Bytes(), nil
}
