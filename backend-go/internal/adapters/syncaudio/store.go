// Package syncaudio reads generation-pinned private sync objects and renders owner-scoped playback.
package syncaudio

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
)

// Bound both decoded expansion and the response. A small range on a larger
// playback artifact only consumes the requested bytes.
const maxBytes = 128 << 20

var errMissing = errors.New("no audio object")

func status(err error, code int) bool {
	e, ok := errors.AsType[*googleapi.Error](err)
	return ok && e.Code == code
}

func (s *Player) lookup(ctx context.Context, key string) (*gcs.Object, error) {
	obj, err := s.Objects.Get(s.Cache, key).Context(ctx).Do()
	if status(err, http.StatusNotFound) {
		return nil, errMissing
	}
	if err != nil || obj.Generation <= 0 || obj.Name != key || obj.Size == 0 {
		return nil, synchttp.ErrUnavailable
	}
	return obj, nil
}

// read checks both the generation and the provider's interval before returning
// bytes. Ignored ranges and short reads cannot become successful partial audio.
func (s *Player) read(ctx context.Context, bucket string, obj *gcs.Object, start, end int, partial bool) ([]byte, error) {
	if start < 0 || end <= start || end-start > maxBytes || obj.Size > 1<<40 || end > int(obj.Size) || obj.Generation <= 0 {
		return nil, synchttp.ErrUnavailable
	}
	get := s.Objects.Get(bucket, obj.Name).IfGenerationMatch(obj.Generation).Context(ctx)
	if partial {
		get.Header().Set("Range", fmt.Sprintf("bytes=%d-%d", start, end-1))
	}
	resp, err := get.Download()
	if err != nil {
		return nil, synchttp.ErrUnavailable
	}
	data, readErr := readInterval(resp, obj.Size, start, end, partial)
	if closeErr := resp.Body.Close(); readErr != nil || closeErr != nil {
		return nil, synchttp.ErrUnavailable
	}
	return data, nil
}

func readInterval(resp *http.Response, size uint64, start, end int, partial bool) ([]byte, error) {
	if partial {
		want := fmt.Sprintf("bytes %d-%d/%d", start, end-1, size)
		if resp.StatusCode != http.StatusPartialContent || resp.Header.Get("Content-Range") != want {
			return nil, synchttp.ErrUnavailable
		}
	} else if resp.StatusCode != http.StatusOK {
		return nil, synchttp.ErrUnavailable
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, int64(end-start)+1))
	if err != nil || len(data) != end-start {
		return nil, synchttp.ErrUnavailable
	}
	return data, nil
}

func mediaType(name string) string {
	if strings.HasSuffix(name, ".mp3") {
		return "audio/mpeg"
	}
	return "audio/wav"
}

func (s *Player) media(ctx context.Context, obj *gcs.Object, spec string) (synchttp.Playback, error) {
	p := synchttp.Playback{Extension: "wav", ContentType: mediaType(obj.Name)}
	if p.ContentType == "audio/mpeg" {
		p.Extension = "mp3"
	}
	if obj.Size > 1<<40 {
		return p, synchttp.ErrUnavailable
	}
	start, end := 0, int(obj.Size)
	if spec != "" {
		p.ObjectSize = end
		var ok bool
		start, end, ok = synchttp.ByteRange(spec, end)
		if !ok {
			return p, nil
		}
	}
	data, err := s.read(ctx, s.Cache, obj, start, end, spec != "")
	p.Audio = data
	return p, err
}

func (s *Player) cached(ctx context.Context, prefix, id string, strictExpiry bool) (*gcs.Object, int64, error) {
	if s.Artifacts {
		obj, err := s.lookup(ctx, "playback/"+prefix+id+".mp3")
		if !errors.Is(err, errMissing) {
			return obj, 0, err
		}
	}
	obj, err := s.lookup(ctx, "merged/"+prefix+id+".wav")
	if errors.Is(err, errMissing) {
		return nil, 0, nil
	}
	if err != nil {
		return nil, 0, err
	}
	expiry, err := time.Parse(time.RFC3339Nano, obj.Metadata["expires_at"])
	if err != nil && strictExpiry || err == nil && !s.Clock.Now().Before(expiry) {
		return nil, obj.Generation, nil
	}
	return obj, 0, nil
}

type publication struct {
	key        string
	generation int64
}

func (s *Player) publish(ctx context.Context, key, id string, generation int64, wav []byte) (publication, error) {
	meta := &gcs.Object{Name: key, ContentType: "audio/wav", Metadata: map[string]string{
		"audio_file_id": id, "expires_at": s.Clock.Now().UTC().Add(72 * time.Hour).Format(time.RFC3339Nano),
	}}
	created, err := s.Objects.Insert(s.Cache, meta).IfGenerationMatch(generation).
		Media(bytes.NewReader(wav), googleapi.ContentType("audio/wav")).Context(ctx).Do()
	if err != nil || created.Generation <= 0 {
		return publication{}, synchttp.ErrUnavailable
	}
	return publication{key, created.Generation}, nil
}

var errRollback = errors.New("syncaudio: cache generation rollback failed")

func (s *playbackRun) rollback(ctx context.Context) error {
	if len(s.created) == 0 {
		return nil
	}
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
	defer cancel()
	var failed error
	for _, pub := range s.created {
		err := s.Objects.Delete(s.Cache, pub.key).Generation(pub.generation).IfGenerationMatch(pub.generation).Context(cleanup).Do()
		if err != nil && !status(err, http.StatusNotFound) {
			failed = errRollback
		}
	}
	return failed
}
