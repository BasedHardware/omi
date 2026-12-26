package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"strconv"
	"strings"

	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
)

type heldSource struct {
	Bucket     string      `json:"bucket"`
	Path       string      `json:"path"`
	Generation json.Number `json:"generation"`
	RawDigest  *string     `json:"raw_sha256"`
	Digest     string      `json:"pcm_sha256"`
	Start      *int        `json:"start_frame"`
	Offset     *int        `json:"offset_frame"`
	Frames     int         `json:"frames"`
	Rate       *int        `json:"sample_rate"`
}

func (h heldReader) materialize(ctx context.Context, uid string, job map[string]any, body []byte) ([]byte, error) {
	var manifest struct {
		Owner        string         `json:"owner_id"`
		Conversation string         `json:"conversation_id"`
		Capture      *float64       `json:"capture_at"`
		Context      map[string]any `json:"context"`
		Refs         []heldSource   `json:"references"`
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	if dec.Decode(&manifest) != nil || dec.Decode(new(any)) != io.EOF || manifest.Owner != uid || manifest.Conversation == "" || manifest.Conversation != job["conversation_id"] || manifest.Context == nil || manifest.Capture == nil || *manifest.Capture != heldFloat(job["capture_at"]) || len(manifest.Refs) < 1 || len(manifest.Refs) > 4096 {
		return nil, synchttp.ErrUnavailable
	}
	frames := math.RoundToEven(heldFloat(job["duration_seconds"]) * 16000)
	if !(frames >= 0 && frames <= 7200*16000) {
		return nil, synchttp.ErrUnavailable
	}
	pcm := make([]byte, int(frames)*2)
	end := 0
	var previous heldSource
	var samples []byte
	for _, ref := range manifest.Refs {
		if ref.Start == nil || ref.Offset == nil || *ref.Start < end || *ref.Offset < 0 || ref.Frames <= 0 || *ref.Start > len(pcm)/2-ref.Frames {
			return nil, synchttp.ErrUnavailable
		}
		if !ref.sameAudio(previous) || samples == nil {
			var err error
			samples, err = h.samples(ctx, uid, manifest.Conversation, ref)
			if err != nil {
				return nil, err
			}
			previous = ref
		}
		if *ref.Offset > len(samples)/2-ref.Frames {
			return nil, synchttp.ErrUnavailable
		}
		end = *ref.Start + ref.Frames
		copy(pcm[2**ref.Start:2*end], samples[2**ref.Offset:])
	}
	return heldWave(pcm, manifest.Context)
}

func (r heldSource) sameAudio(other heldSource) bool {
	return r.RawDigest == other.RawDigest && r.Bucket == other.Bucket && r.Path == other.Path && r.Generation == other.Generation && r.Digest == other.Digest && (r.Rate == other.Rate || r.Rate != nil && other.Rate != nil && *r.Rate == *other.Rate)
}

func (r heldSource) valid(uid, cid string) bool {
	private := os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC")
	if private == "" {
		private = "omi-private-cloud-sync"
	}
	derived := strings.TrimSpace(os.Getenv("BUCKET_AUDIO_DERIVED"))
	regional := strings.TrimSpace(os.Getenv("BUCKET_AUDIO_CANONICAL_REGIONAL"))
	prefix := uid + "/" + cid + "/"
	live := strings.HasPrefix(r.Path, "raw-live/"+prefix)
	if !live && !strings.HasPrefix(r.Path, "chunks/"+prefix) || r.Bucket == "" || r.Bucket != private && r.Bucket != derived && (!live || r.Bucket != regional) {
		return false
	}
	for part := range strings.SplitSeq(r.Path, "/") {
		if part == "." || part == ".." {
			return false
		}
	}
	return true
}

func (h heldReader) samples(ctx context.Context, uid, cid string, r heldSource) ([]byte, error) {
	generation, err := r.Generation.Int64()
	if err != nil || generation <= 0 || !r.valid(uid, cid) {
		return nil, synchttp.ErrUnavailable
	}
	client, err := h.objects()
	if err != nil {
		return nil, err
	}
	get := func() *storage.ObjectsGetCall {
		return client.Get(r.Bucket, r.Path).Generation(generation).IfGenerationMatch(generation).Context(ctx)
	}
	meta, err := get().Do()
	if err != nil || meta.Size == 0 || meta.Size > 256<<20 || meta.Generation != generation {
		return nil, synchttp.ErrUnavailable
	}
	req := get()
	if meta.Metageneration > 0 {
		req.IfMetagenerationMatch(meta.Metageneration)
	}
	res, err := req.Download()
	if err != nil {
		return nil, err
	}
	raw, err := io.ReadAll(io.LimitReader(res.Body, int64(meta.Size)+1))
	closeErr := res.Body.Close()
	if closeErr != nil || err != nil || len(raw) != int(meta.Size) {
		return nil, synchttp.ErrUnavailable
	}
	if strings.HasSuffix(r.Path, ".enc") || meta.Metadata["encrypted"] == "true" {
		var plain []byte
		for len(raw) > 0 {
			chunk, n, e := h.codec.OpenAudioChunk(uid, raw)
			if e != nil || n <= 0 {
				return nil, synchttp.ErrUnavailable
			}
			plain = append(plain, chunk...)
			raw = raw[n:]
		}
		raw = plain
	}
	pcm, err := r.decode(ctx, raw, meta.Metadata)
	if err != nil || fmt.Sprintf("%x", sha256.Sum256(pcm)) != r.Digest {
		return nil, synchttp.ErrUnavailable
	}
	return pcm, nil
}

func (r heldSource) decode(ctx context.Context, raw []byte, m map[string]string) ([]byte, error) {
	rate, channels := 16000, 1
	var err error
	switch {
	case strings.HasPrefix(r.Path, "raw-live/"):
		if m["channels"] == "2" {
			channels = 2
		}
		if m["channels"] != "1" && channels != 2 || m["sha256"] != fmt.Sprintf("%x", sha256.Sum256(raw)) {
			return nil, synchttp.ErrUnavailable
		}
		rate, err = strconv.Atoi(m["sample_rate"])
		switch m["format"] {
		case "pcm16le":
		case "pcm8-u8":
			out := make([]byte, len(raw)*2)
			for i, s := range raw {
				out[i*2+1] = s ^ 128
			}
			raw = out
		case "omi-wal-uint32le-opus-v1":
			if channels != 1 || err != nil {
				return nil, synchttp.ErrUnavailable
			}
			raw, err = heldOpus(ctx, raw, m, rate)
		default:
			return nil, synchttp.ErrUnavailable
		}
	case strings.Contains(r.Path, ".opus"):
		return r.opusChunk(ctx, raw, m)
	case r.Rate != nil:
		rate = *r.Rate
	case m["record_sample_rate"] != "":
		rate, err = strconv.Atoi(m["record_sample_rate"])
	}
	if err != nil || rate < 8000 || rate > 48000 || len(raw)%(2*channels) != 0 || len(raw) == 0 {
		return nil, synchttp.ErrUnavailable
	}
	if rate != 16000 || channels != 1 {
		return heldResample(raw, rate, channels), nil
	}
	return raw, nil
}

// audioop.ratecv interpolates each channel before tomono averages them.
func heldResample(raw []byte, rate, channels int) []byte {
	count := (len(raw)/(2*channels)-1)*16000/rate + 1
	out := make([]byte, 2*count)
	sample := func(i int) int64 {
		v := int64(binary.LittleEndian.Uint16(raw[i*2:]))
		if v >= 32768 {
			v -= 65536
		}
		return v << 16
	}
	for i := range count {
		n, frac := i*rate/16000, i*rate%16000
		var mono int64
		for c := range channels {
			idx := n*channels + c
			v := sample(idx)
			if frac != 0 {
				v = (v*int64(16000-frac) + sample(idx+channels)*int64(frac)) / 16000
			}
			mono += v >> 16
		}
		if channels == 2 {
			mono >>= 1
		}
		binary.LittleEndian.PutUint16(out[i*2:], uint16(mono&65535))
	}
	return out
}

func heldWave(pcm []byte, context map[string]any) ([]byte, error) {
	context["version"] = 1
	data, err := syncIdentityJSON(context)
	if err != nil || len(data) > 65536 {
		return nil, synchttp.ErrUnavailable
	}
	n, extra := len(pcm), len(data)
	if n < 0 || n > 7200*32000 || extra < 0 || extra > 65536 {
		return nil, synchttp.ErrUnavailable
	}
	size, body := uint32(n), uint32(extra)
	riff := 44 + size + body + body%2
	wave := make([]byte, riff+8)
	copy(wave, "RIFF")
	binary.LittleEndian.PutUint32(wave[4:], riff)
	copy(wave[8:], "WAVEfmt ")
	binary.LittleEndian.PutUint32(wave[16:], 16)
	binary.LittleEndian.PutUint16(wave[20:], 1)
	binary.LittleEndian.PutUint16(wave[22:], 1)
	binary.LittleEndian.PutUint32(wave[24:], 16000)
	binary.LittleEndian.PutUint32(wave[28:], 32000)
	binary.LittleEndian.PutUint16(wave[32:], 2)
	binary.LittleEndian.PutUint16(wave[34:], 16)
	copy(wave[36:], "data")
	binary.LittleEndian.PutUint32(wave[40:], size)
	copy(wave[44:], pcm)
	tail := wave[44+len(pcm):]
	copy(tail, "OMIM")
	binary.LittleEndian.PutUint32(tail[4:], body)
	copy(tail[8:], data)
	return wave, nil
}

func heldOpus(ctx context.Context, raw []byte, m map[string]string, rate int) ([]byte, error) {
	if m["gap_count"] != "" && m["gap_count"] != "0" || rate < 8000 || rate > 48000 {
		return nil, synchttp.ErrUnavailable
	}
	var pcm []byte
	count, e := readWAL(ctx, raw, rate, func(chunk []byte) error {
		if len(pcm)+len(chunk) > 256<<20 {
			return synchttp.ErrUnavailable
		}
		pcm = append(pcm, chunk...)
		return nil
	})
	seq := strings.ToLower(m["sequence_count"])
	if e != nil || seq != "" && seq != "unknown" && seq != strconv.Itoa(count) {
		return nil, synchttp.ErrUnavailable
	}
	return pcm, nil
}

// Stored .opus chunks have a packet count and an unpadded byte count.
// Raw-live WALs use a different framing and have no such header.
func (r heldSource) opusChunk(ctx context.Context, raw []byte, meta map[string]string) ([]byte, error) {
	digest, has := meta["sha256"]
	if has || r.RawDigest != nil {
		sum := fmt.Sprintf("%x", sha256.Sum256(raw))
		if has && digest != sum || r.RawDigest != nil && *r.RawDigest != sum {
			return nil, synchttp.ErrUnavailable
		}
	}
	if len(raw) < 8 {
		return nil, synchttp.ErrUnavailable
	}
	packets, size := binary.LittleEndian.Uint32(raw), int(binary.LittleEndian.Uint32(raw[4:]))
	pcm, rest, err := decodeHeldChunk(ctx, raw[8:], packets)
	if err != nil {
		return nil, err
	}
	if (has || r.RawDigest != nil) && (rest != 0 || !heldChunkSize(size, len(pcm), meta["v2_samples"])) {
		return nil, synchttp.ErrUnavailable
	}
	if size > 0 && size < len(pcm) {
		pcm = pcm[:size]
	}
	return pcm, nil
}

func heldChunkSize(size, decoded int, samples string) bool {
	if size > decoded || size%2 != 0 || decoded == 0 {
		return false
	}
	if samples == "" || strings.EqualFold(samples, "unknown") {
		return true
	}
	n, err := strconv.ParseUint(samples, 10, 32)
	return err == nil && int(n)*2 == cmp.Or(size, decoded)
}

func decodeHeldChunk(ctx context.Context, raw []byte, packets uint32) (pcm []byte, rest int, err error) {
	dec, err := opusdec.NewOpus(16000)
	if err != nil {
		return nil, 0, err
	}
	defer func() {
		if e := dec.Close(); err == nil {
			err = e
		}
	}()
	for range packets {
		if len(raw) < 2 || ctx.Err() != nil {
			return nil, 0, synchttp.ErrUnavailable
		}
		n := int(binary.LittleEndian.Uint16(raw))
		raw = raw[2:]
		if n == 0 || n > len(raw) {
			return nil, 0, synchttp.ErrUnavailable
		}
		prev := len(pcm)
		pcm, err = dec.Decode(pcm, raw[:n])
		if err != nil || len(pcm)-prev > 640 || len(pcm) > 256<<20 {
			return nil, 0, synchttp.ErrUnavailable
		}
		raw = raw[n:]
	}
	return pcm, len(raw), nil
}
