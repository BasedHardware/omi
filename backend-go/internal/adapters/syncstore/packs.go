package syncstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const maxManifest = 4 << 20

var errPack = errors.New("invalid custody pack")

func (r Receipts) list(ctx context.Context, uid string, q synchttp.Sparse) ([][2]int64, error) {
	var ranges [][2]int64
	err := r.candidates(ctx, uid, q, func(item *gcs.Object, span [2]int64) (bool, error) {
		match, err := r.committed(ctx, uid, item, q, span)
		ranges = append(ranges, match...)
		return false, err
	})
	return ranges, err
}

func (r Receipts) candidates(ctx context.Context, uid string, q synchttp.Sparse, visit func(*gcs.Object, [2]int64) (bool, error)) error {
	prefix := fmt.Sprintf("raw-live/%s/%s/%d/0/", uid, q.Conversation, *q.Hour)
	remaining, checked, token := int64(512), 0, ""
	for remaining > 0 {
		page, err := r.Objects.List(r.Bucket).Prefix(prefix).MaxResults(remaining).PageToken(token).Context(ctx).Do()
		if err != nil {
			return err
		}
		for _, item := range page.Items[:min(len(page.Items), int(remaining))] {
			span, ok, err := candidate(item, prefix, q)
			if err != nil {
				return err
			}
			if !ok {
				continue
			}

			if checked == 16 {
				return nil
			}
			checked++
			done, err := visit(item, span)
			if err != nil || done {
				return err
			}
		}
		if page.NextPageToken == "" {
			break
		}
		token = page.NextPageToken
		remaining -= int64(len(page.Items))
	}
	return nil
}

func candidate(item *gcs.Object, prefix string, q synchttp.Sparse) ([2]int64, bool, error) {
	var span [2]int64
	if item == nil || !strings.HasPrefix(item.Name, prefix) {
		return span, false, errPack
	}
	m := item.Metadata
	if m["receipt_root"] != q.Root || m["receipt_epoch"] != strconv.FormatInt(*q.Epoch, 10) {
		return span, false, nil
	}
	start, err := strconv.ParseInt(m["receipt_first"], 10, 64)
	if err != nil {
		return span, false, errPack
	}
	count, err := strconv.ParseInt(m["receipt_count"], 10, 64)
	if err != nil {
		return span, false, errPack
	}
	end := start + count
	return [2]int64{start, end}, start < *q.First+int64(q.Count) && end > *q.First && m["custody_manifest_path"] != "", nil
}

func (r Receipts) manifest(ctx context.Context, uid, path string) ([]byte, error) {
	if !strings.HasPrefix(path, "audio-outbox/"+uid+"/") {
		return nil, errPack
	}
	meta, err := r.Objects.Get(r.Bucket, path).Context(ctx).Do()
	if err != nil {
		return nil, err
	}
	return r.readVerified(ctx, uid, path, meta, maxManifest)
}

func (r Receipts) readVerified(ctx context.Context, uid, path string, meta *gcs.Object, limit int64) ([]byte, error) {
	if meta.Size == 0 || limit < 0 || meta.Generation <= 0 || meta.Size > uint64(limit) {
		return nil, errPack
	}
	response, err := r.Objects.Get(r.Bucket, path).IfGenerationMatch(meta.Generation).Context(ctx).Download()
	if err != nil {
		return nil, err
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, limit+1))
	if err = errors.Join(err, response.Body.Close()); err != nil {
		return nil, err
	}
	if int64(len(raw)) > limit {
		return nil, errPack
	}
	if meta.Metadata["encrypted"] == "true" {
		raw, err = decryptAudio(r.Codec, uid, raw)
		if err != nil {
			return nil, err
		}
	}
	if fmt.Sprintf("%x", sha256.Sum256(raw)) != meta.Metadata["sha256"] {
		return nil, errPack
	}
	return raw, nil
}

type frame struct {
	Offset   json.RawMessage `json:"byte_offset"`
	Bytes    json.RawMessage `json:"bytes"`
	SHA256   json.RawMessage `json:"sha256"`
	Start    *float64        `json:"start"`
	Samples  *int64          `json:"samples"`
	Sequence *int64          `json:"sequence"`
	Gap      *bool           `json:"gap_before"`
	Source   struct {
		Root  string `json:"capture_root"`
		Epoch *int64 `json:"clock_epoch"`
		First *int64 `json:"source_frame"`
	} `json:"source"`
}

func (r Receipts) table(ctx context.Context, uid string, item *gcs.Object) ([]frame, int64, error) {
	raw, err := r.manifest(ctx, uid, item.Metadata["custody_manifest_path"])
	if err != nil {
		return nil, 0, err
	}
	var pack struct {
		Schema  string `json:"schema"`
		Capture struct {
			Rate   int64  `json:"sample_rate"`
			Schema string `json:"frame_schema"`
		} `json:"capture"`
		Media  map[string]string `json:"media"`
		Frames []frame           `json:"frames"`
	}
	if json.Unmarshal(raw, &pack) != nil || pack.Schema != "audio_custody_v1" || pack.Capture.Schema != "audio_frames_v1" {
		return nil, 0, errPack
	}
	media := pack.Media
	if len(media) != 4 || media["bucket"] != r.Bucket || media["path"] != item.Name || media["generation"] != strconv.FormatInt(item.Generation, 10) || media["sha256"] != item.Metadata["sha256"] {
		return nil, 0, errPack
	}
	if !validFrames(pack.Frames, pack.Capture.Rate) {
		return nil, 0, errPack
	}
	return pack.Frames, pack.Capture.Rate, nil
}

func (r Receipts) committed(ctx context.Context, uid string, item *gcs.Object, q synchttp.Sparse, span [2]int64) ([][2]int64, error) {
	frames, _, err := r.table(ctx, uid, item)
	if err != nil {
		return nil, err
	}
	if int64(len(frames)) != span[1]-span[0] {
		return nil, nil
	}
	for i, f := range frames {
		s := f.Source
		if s.Root != q.Root || s.Epoch == nil || *s.Epoch != *q.Epoch || s.First == nil || *s.First != span[0]+int64(i) {
			return nil, nil
		}
	}
	return [][2]int64{{max(span[0], *q.First), min(span[1], *q.First+int64(q.Count))}}, nil
}

func validFrames(frames []frame, rate int64) bool {
	if len(frames) == 0 || len(frames) > 4096 || rate <= 0 {
		return false
	}
	var end float64
	for i, f := range frames {
		if f.Start == nil || f.Samples == nil || *f.Samples <= 0 || f.Sequence == nil || f.Gap == nil {
			return false
		}
		delta := *f.Start - end
		if i > 0 && (*f.Sequence <= *frames[i-1].Sequence || delta < -0.001 || *f.Gap != (math.Abs(delta) > 0.002)) {
			return false
		}
		end = *f.Start + float64(*f.Samples)/float64(rate)
	}
	return true
}

func decryptAudio(codec crypt.Codec, uid string, raw []byte) ([]byte, error) {
	var plain []byte
	for len(raw) > 0 {
		chunk, n, e := codec.OpenAudioChunk(uid, raw)
		if e != nil {
			return nil, e
		}
		plain = append(plain, chunk...)
		raw = raw[n:]
	}
	return plain, nil
}
