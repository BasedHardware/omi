package batchfollow

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"io"
	"math"
	"net/http"
	"strconv"

	"google.golang.org/api/googleapi"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/objectlake"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// OpusEncoder provides the Python private playback encoding (length-prefixed
// Opus frames for PCM16 / 16 kHz mono), not an Ogg file.
type OpusEncoder interface {
	EncodePCM16(samples []byte) ([]byte, error)
}

// PrivateChunks writes playback objects in the legacy private-cloud layout
// (backend/utils/other/storage.py:836-955).
type PrivateChunks struct {
	Objects ObjectAudio
	Encoder OpusEncoder
	Codec   crypt.Codec
}

// PutPCM creates the new chunk or recovers a previous successful attempt.
// A different rendition replaces only the exact generation that was inspected.
func (p PrivateChunks) PutPCM(ctx context.Context, g queue.Guarded, chunk PCMChunk) (batch.ObjectRef, error) {
	uid := g.Tenant()
	if p.Encoder == nil || p.Objects.PrivateBucket == "" || !component(uid) || !component(chunk.Target) || !finite(chunk.Timestamp) ||
		len(chunk.Samples) == 0 || len(chunk.Samples)%2 != 0 {
		return batch.ObjectRef{}, ErrConfiguration
	}
	if err := p.Objects.Current(ctx, g, chunk.Source); err != nil {
		return batch.ObjectRef{}, err
	}
	opus, err := p.Encoder.EncodePCM16(chunk.Samples)
	if err != nil || len(opus) == 0 {
		return batch.ObjectRef{}, errAudioRange
	}
	payload, ext, err := p.protect(uid, chunk.Protection, opus)
	if err != nil {
		return batch.ObjectRef{}, err
	}
	name := "chunks/" + uid + "/" + chunk.Target + "/" + strconv.FormatFloat(chunk.Timestamp, 'f', 3, 64) + ext
	stamp := strconv.FormatFloat(chunk.Timestamp, 'f', -1, 64)
	meta := &storage.Object{Name: name, ContentType: "application/octet-stream", Metadata: map[string]string{
		"v2_start": stamp, "v2_playback_start": stamp, "v2_samples": strconv.Itoa(len(chunk.Samples) / 2),
		"v2_sample_rate": "16000", "canonical": "false", "codec": "opus", "rendition": "sync-pcm-reencode",
	}}
	written, err := p.insert(ctx, g, chunk.Source, meta, payload, 0)
	if api, ok := errors.AsType[*googleapi.Error](err); ok && api.Code == http.StatusPreconditionFailed {
		written, err = p.replace(ctx, g, chunk.Source, meta, payload, opus, chunk.Protection == "enhanced")
	}
	if err != nil {
		return batch.ObjectRef{}, objectError(err)
	}
	if written == nil || written.Generation < 1 {
		return batch.ObjectRef{}, objectlake.ErrUnavailable
	}
	return batch.ObjectRef{URI: "gs://" + p.Objects.PrivateBucket + "/" + name, Generation: written.Generation}, nil
}

func (p PrivateChunks) protect(uid, protection string, opus []byte) ([]byte, string, error) {
	switch protection {
	case "standard":
		return opus, ".opus", nil
	case "enhanced":
		encoded, err := p.Codec.Seal(uid, opus)
		if err != nil {
			return nil, "", err
		}
		raw, err := base64.StdEncoding.DecodeString(encoded)
		if err != nil {
			return nil, "", crypt.ErrUnreadable
		}
		length := len(raw)
		if length < 0 || length > math.MaxUint32 {
			return nil, "", crypt.ErrUnreadable
		}
		return append(binary.BigEndian.AppendUint32(nil, uint32(length)), raw...), ".opus.enc", nil
	default:
		return nil, "", objectlake.ErrRestricted
	}
}

func (p PrivateChunks) insert(ctx context.Context, g queue.Guarded, source batch.ObjectRef, meta *storage.Object, payload []byte, generation int64) (*storage.Object, error) {
	if err := p.Objects.Current(ctx, g, source); err != nil {
		return nil, err
	}
	return p.Objects.Storage.Objects.Insert(p.Objects.PrivateBucket, meta).IfGenerationMatch(generation).
		Media(bytes.NewReader(payload)).Context(ctx).Do()
}

func (p PrivateChunks) replace(ctx context.Context, g queue.Guarded, source batch.ObjectRef, meta *storage.Object, payload, opus []byte, encrypted bool) (*storage.Object, error) {
	client := p.Objects.Storage.Objects
	bucket := p.Objects.PrivateBucket
	current, err := client.Get(bucket, meta.Name).Context(ctx).Do()
	if err != nil || current.Generation < 1 {
		return nil, errors.Join(objectlake.ErrChanged, err)
	}
	same, err := p.sameChunk(ctx, g.Tenant(), current, opus, encrypted)
	if err != nil {
		return nil, err
	}
	if same {
		return current, nil
	}
	return p.insert(ctx, g, source, meta, payload, current.Generation)
}

func (p PrivateChunks) sameChunk(ctx context.Context, uid string, current *storage.Object, opus []byte, encrypted bool) (bool, error) {
	if current.Size > uint64(len(opus)+32) {
		return false, nil
	}
	response, err := p.Objects.Storage.Objects.Get(p.Objects.PrivateBucket, current.Name).
		IfGenerationMatch(current.Generation).Context(ctx).Download()
	if err != nil {
		return false, err
	}
	body, readErr := io.ReadAll(io.LimitReader(response.Body, int64(len(opus)+33)))
	if ioErr := errors.Join(readErr, response.Body.Close()); ioErr != nil {
		return false, ioErr
	}
	if encrypted {
		if len(body) < 4 || int(binary.BigEndian.Uint32(body)) != len(body)-4 {
			return false, crypt.ErrUnreadable
		}
		body, err = p.Codec.Open(uid, base64.StdEncoding.EncodeToString(body[4:]))
		if err != nil {
			return false, err
		}
	}
	return bytes.Equal(body, opus), nil
}
