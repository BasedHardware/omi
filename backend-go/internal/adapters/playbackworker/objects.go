package playbackworker

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"slices"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

type objects struct {
	service *gcs.ObjectsService
}

func status(err error, code int) bool {
	var apiErr *googleapi.Error
	return errors.As(err, &apiErr) && apiErr.Code == code
}

func (o objects) lookup(ctx context.Context, bucket, key string) (int64, error) {
	item, err := o.service.Get(bucket, key).Context(ctx).Do()
	if status(err, http.StatusNotFound) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	if item.Generation <= 0 {
		return 0, errRetry
	}
	return item.Generation, nil
}

func download(ctx context.Context, s *gcs.ObjectsService, bucket, key string, gen, meta, limit int64) ([]byte, error) {
	if gen <= 0 {
		return nil, pb.ErrInvalid
	}
	call := s.Get(bucket, key).IfGenerationMatch(gen)
	if meta > 0 {
		call.IfMetagenerationMatch(meta)
	}
	resp, err := call.Context(ctx).Download()
	if err != nil {
		return nil, err
	}

	data, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if closeErr := resp.Body.Close(); closeErr != nil || err != nil || int64(len(data)) > limit {
		return nil, errRetry
	}
	return data, nil
}

func valid(spans []pb.Span) bool {
	return len(spans) > 0 && !slices.ContainsFunc(spans, func(s pb.Span) bool {
		return !pb.ID(s.File) || s.Length <= 0 || s.Offset < 0
	})
}

func (o objects) manifest(ctx context.Context, bucket, key string) ([]pb.Span, int64, error) {
	gen, err := o.lookup(ctx, bucket, key)
	if err != nil || gen == 0 {
		return nil, 0, err
	}
	raw, err := download(ctx, o.service, bucket, key, gen, 0, 1<<20)
	if err != nil {
		return nil, 0, err
	}
	spans := parseSpans(raw)
	if !valid(spans) {
		return nil, gen, pb.ErrInvalid
	}
	return spans, gen, nil
}

func (o objects) cached(ctx context.Context, b *build) ([]pb.Span, bool, error) {
	bucket, key := b.destination, b.key()
	gen, err := o.lookup(ctx, bucket, key)
	if err != nil || gen == 0 || b.Version != 2 {
		return nil, gen > 0, err
	}
	if b.stamped() {
		return nil, true, nil
	}
	spans, version, err := o.manifest(ctx, bucket, key+".manifest.json")
	if errors.Is(err, pb.ErrInvalid) {
		return nil, false, nil
	}
	return spans, version > 0 && err == nil, err
}

// create never overwrites a rival. If the fence moves, roll back only our generation.
func (o objects) create(ctx context.Context, c apix.Call, bucket string, item *gcs.Object, data []byte, expected int64, guard func(apix.Call) error) (bool, error) {
	if err := guard(c); err != nil {
		return false, err
	}
	saved, err := o.service.Insert(bucket, item).IfGenerationMatch(expected).Media(bytes.NewReader(data), googleapi.ContentType(item.ContentType)).Context(ctx).Do()
	if status(err, http.StatusPreconditionFailed) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if saved.Generation <= 0 {
		return false, errRetry
	}
	if err := guard(c); err != nil {
		rollback := o.service.Delete(bucket, item.Name).IfGenerationMatch(saved.Generation).Context(ctx).Do()
		if rollback != nil && !status(rollback, http.StatusNotFound) && !status(rollback, http.StatusPreconditionFailed) {
			return false, errRetry
		}
		return false, err
	}
	return true, nil
}

func (o objects) publish(ctx context.Context, c apix.Call, b *build, data []byte, spans []pb.Span, guard func(apix.Call) error) error {
	bucket, key := b.destination, b.key()
	media := &gcs.Object{Name: key, ContentType: "audio/mpeg"}
	if b.Version == 2 {
		if err := o.sidecar(ctx, c, bucket, key, spans, guard); err != nil {
			return err
		}
		media.Metadata = map[string]string{"playback_manifest": "v1"}
	}
	created, err := o.create(ctx, c, bucket, media, data, 0, guard)
	if err != nil || created {
		return err
	}
	// Stamp only a complete winner, including after a lost race.
	existing, found, err := o.cached(ctx, b)
	if err != nil || !found || b.Version == 2 && !b.stamped() && !slices.Equal(existing, spans) {
		return errRetry
	}
	return guard(c)
}

func (o objects) mark(ctx context.Context, c apix.Call, b *build, reason string, guard func(apix.Call) error) error {
	bucket := b.destination
	key := "playback/" + b.UID + "/" + b.Conversation + "/" + b.FileID + ".unavailable"
	if b.Version == 2 {
		reason = b.fingerprint + ":" + reason
	}
	gen, err := o.lookup(ctx, bucket, key)
	if err != nil {
		return err
	}
	created, err := o.create(ctx, c, bucket, &gcs.Object{Name: key, ContentType: "text/plain"}, []byte(reason), gen, guard)
	if err != nil {
		return err
	}
	if !created {
		return errRetry
	}
	return nil
}

// Reject absent/null offsets. Decoding straight to float64 would quietly
// convert both to zero and make a damaged manifest look like valid audio.
func parseSpans(raw []byte) []pb.Span {
	var rows []doc
	if json.Unmarshal(raw, &rows) != nil {
		return nil
	}
	spans := make([]pb.Span, 0, len(rows))
	for _, d := range rows {
		offset, ok := pb.Number(d["artifact_offset"])
		wall, validWall := pb.Number(d["wall_offset"])
		length, validLength := pb.Number(d["len"])
		if !ok || !validWall || !validLength {
			return nil
		}
		spans = append(spans, pb.Span{File: pb.Text(d["file_id"]), Wall: wall, Offset: offset, Length: length})
	}
	return spans
}

func (o objects) sidecar(ctx context.Context, c apix.Call, bucket, key string, spans []pb.Span, guard func(apix.Call) error) error {
	if !valid(spans) {
		return pb.ErrInvalid
	}
	raw, err := json.Marshal(spans)
	if err != nil || len(raw) > 1<<20 {
		return pb.ErrInvalid
	}
	sidecar := &gcs.Object{Name: key + ".manifest.json", ContentType: "application/json"}
	created, err := o.create(ctx, c, bucket, sidecar, raw, 0, guard)
	if err != nil {
		return err
	}
	if created {
		return nil
	}

	existing, gen, readErr := o.manifest(ctx, bucket, sidecar.Name)
	if errors.Is(readErr, pb.ErrInvalid) && gen > 0 {
		repaired, repairErr := o.create(ctx, c, bucket, sidecar, raw, gen, guard)
		if repairErr != nil {
			return repairErr
		}
		if !repaired {
			return errRetry
		}
	} else if readErr != nil || !slices.Equal(existing, spans) {
		return errRetry
	}

	return nil
}
