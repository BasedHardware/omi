// Package playbackworker builds immutable playback MP3s inside a Cloud Tasks request.
package playbackworker

import (
	"bytes"
	"cmp"
	"crypto"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"time"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type doc = pb.Doc

func pyValue(v any) (pushd.JSONValue, error) {
	switch x := v.(type) {
	case nil:
		return pushd.JNull(), nil
	case string:
		return pushd.JStr(x), nil
	case int64:
		return pushd.JInt(x), nil
	case float64:
		return pushd.JFloat(x), nil
	case bool:
		return pushd.JBool(x), nil
	case time.Time:
		layout := "2006-01-02 15:04:05"
		if x.Nanosecond()/1000 != 0 {
			layout += ".000000"
		}
		return pushd.JStr(x.Format(layout + "-07:00")), nil
	case []any:
		a := make([]pushd.JSONValue, len(x))
		for i, e := range x {
			j, err := pyValue(e)
			if err != nil {
				return pushd.JNull(), err
			}
			a[i] = j
		}
		return pushd.JList(a...), nil
	case doc:
		a := make([]pushd.JSONMember, 0, len(x))
		for k, e := range x {
			j, err := pyValue(e)
			if err != nil {
				return pushd.JNull(), err
			}
			a = append(a, pushd.JSONMember{Key: k, Value: j})
		}
		return pushd.JObject(a...), nil
	}
	return pushd.JNull(), pb.ErrInvalid
}

func encode(v any) ([]byte, error) {
	j, err := pyValue(v)
	if err != nil {
		return nil, err
	}
	return j.Encode(pushd.JSONStyle{SortKeys: true})
}
func digest(v any) (string, error) {
	b, err := encode(v)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:]), nil
}

func project(d doc, keys ...string) doc {
	out := doc{}
	for _, k := range keys {
		out[k] = d[k]
	}
	return out
}

func fingerprint(files []doc, origin any) (string, error) {
	type item struct {
		key   []byte
		value doc
	}
	items := make([]item, 0, len(files))
	for _, f := range files {
		m := project(f, "id", "source_fingerprint", "chunk_timestamps", "chunk_spans", "started_at", "duration")
		key, err := encode(m)
		if err != nil {
			return "", err
		}
		items = append(items, item{key, m})
	}
	slices.SortFunc(items, func(a, b item) int { return bytes.Compare(a.key, b.key) })
	parts := make([]any, len(items))
	for i, it := range items {
		parts[i] = it.value
	}
	return digest(doc{"format": "dense-gap-collapse-spans-mp3-48k-16khz-v1", "files": parts, "origin": origin})
}

func bounds(raw any) any {
	d, isMap := raw.(doc)
	if !isMap {
		return nil
	}
	a, ok := pb.Number(d["start"])
	b, valid := pb.Number(d["end"])
	if !ok || !valid || b <= a {
		return nil
	}
	return []any{pb.Round(a), pb.Round(b)}
}

// The twelve-character eager name is a legacy cache key only.
func eagerFingerprint(files []doc) (string, error) {
	files = slices.Clone(files)
	slices.SortStableFunc(files, func(a, b doc) int { return cmp.Compare(pb.Text(a["id"]), pb.Text(b["id"])) })
	parts := make([]any, 0, len(files))
	for _, f := range files {
		stamps, err := pb.Timestamps(f)
		if err != nil {
			return "", err
		}
		if len(stamps) == 0 || pb.Text(f["id"]) == "" {
			continue
		}
		last := lastTimestamp(f, stamps[len(stamps)-1])
		p := []any{f["id"], int64(len(stamps)), last}
		if spans, ok := f["chunk_spans"].([]any); ok && len(spans) > 0 {
			a := make([]any, len(spans))
			for i, v := range spans {
				a[i] = bounds(v)
			}
			p = append(p, a)
		}
		parts = append(parts, p)
	}
	b, err := encode(parts)
	if err != nil {
		return "", err
	}
	if !crypto.SHA1.Available() {
		return "", pb.ErrInvalid
	}
	h := crypto.SHA1.New()
	_, _ = h.Write(b)
	return hex.EncodeToString(h.Sum(nil))[:12], nil
}

func lastTimestamp(f doc, maxStamp float64) any {
	if raw, ok := f["chunk_timestamps"].([]any); ok {
		for _, v := range slices.Backward(raw) {
			if n, valid := pb.Number(v); valid && n == maxStamp {
				if _, integer := v.(int64); integer {
					return v
				}
				break
			}
		}
	}
	return pb.Round(maxStamp)
}
