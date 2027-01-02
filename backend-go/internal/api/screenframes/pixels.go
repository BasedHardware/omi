package screenframes

import (
	"bytes"
	"context"
	"errors"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	_ "image/png" // register PNG with image.Decode
	"io"
	"math"
	"mime"
	"mime/multipart"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const jpegType = "image/jpeg"

type uploadInput struct {
	id         string
	device     Device
	image      []byte
	imageError *apix.Error
}

type photoInput struct {
	conversation, id string
}

func decodeUpload(in apix.Input) (uploadInput, *apix.Error) {
	id, err := requestID(in)
	if err != nil {
		return uploadInput{}, err
	}
	device := query(in, "device_id")
	if !textLength(device, 1, 256) {
		return uploadInput{}, issue("query", "device_id", "value_error", "Invalid device_id")
	}
	generation, err := queryInt(in, "account_generation", 0, 0, math.MaxInt64, true)
	if err != nil {
		return uploadInput{}, err
	}
	mediaType, params, parseErr := mime.ParseMediaType(in.Header("Content-Type"))
	if parseErr != nil || mediaType != "multipart/form-data" || params["boundary"] == "" {
		return uploadInput{}, issue("body", "file", "missing", "Field required")
	}
	r := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	payload, err := uploadPart(r)
	// Missing form fields are model errors. Python only checks the image
	// after the account generation has been authorized.
	if err != nil && err.Status == 422 {
		return uploadInput{}, err
	}
	return uploadInput{id, Device{device, generation}, payload, err}, nil
}

func uploadPart(r *multipart.Reader) ([]byte, *apix.Error) {
	for {
		part, err := r.NextPart()
		if err != nil {
			return nil, issue("body", "file", "missing", "Field required")
		}
		if part.FormName() != "file" {
			continue
		}
		switch strings.ToLower(part.Header.Get("Content-Type")) {
		case "image/png", jpegType:
		default:
			return nil, refusal(415, reasonImage, "frame_upload_requires_image")
		}
		payload, err := io.ReadAll(io.LimitReader(part, MaxUploadBytes+1))
		if err != nil {
			return nil, refusal(415, reasonImage, "frame_upload_invalid_image")
		}
		if len(payload) > MaxUploadBytes {
			return nil, refusal(413, reasonImage, "frame_upload_too_large")
		}
		return payload, nil
	}
}

func canonicalImage(raw []byte) ([]byte, *apix.Error) {
	config, _, err := image.DecodeConfig(bytes.NewReader(raw))
	if err != nil {
		return nil, refusal(415, reasonImage, "frame_upload_invalid_image")
	}
	if config.Width < 1 || config.Height < 1 || config.Width > 25_000_000/config.Height {
		return nil, refusal(413, reasonImage, "frame_upload_dimensions_too_large")
	}
	source, _, err := image.Decode(bytes.NewReader(raw))
	if err != nil {
		return nil, refusal(415, reasonImage, "frame_upload_invalid_image")
	}
	var data bytes.Buffer
	if err := jpeg.Encode(&data, resizeOnWhite(source), &jpeg.Options{Quality: 85}); err != nil {
		return nil, refusal(415, reasonImage, "frame_upload_invalid_image")
	}
	return data.Bytes(), nil
}

func resizeOnWhite(im image.Image) image.Image {
	bounds := im.Bounds()
	w, h := bounds.Dx(), bounds.Dy()
	scale := min(1, 1920/float64(max(w, h)), math.Sqrt(2_500_000/float64(w*h)))
	width, height := max(1, int(float64(w)*scale)), max(1, int(float64(h)*scale))
	dst := image.NewRGBA(image.Rect(0, 0, width, height))
	draw.Draw(dst, dst.Bounds(), image.NewUniform(color.White), image.Point{}, draw.Src)
	if width == w && height == h {
		draw.Draw(dst, dst.Bounds(), im, bounds.Min, draw.Over)
		return dst
	}
	for y := range height {
		for x := range width {
			r, g, b, a := im.At(bounds.Min.X+x*w/width, bounds.Min.Y+y*h/height).RGBA()
			white := 65535 - a
			dst.Set(x, y, color.RGBA64{R: colorChannel(r + white), G: colorChannel(g + white), B: colorChannel(b + white), A: 65535})
		}
	}
	return dst
}

func colorChannel(v uint32) uint16 {
	if v > math.MaxUint16 {
		return math.MaxUint16
	}
	return uint16(v)
}

func (s service) upload(ctx context.Context, call apix.Call, req uploadInput) (Envelope, error) {
	if err := s.Promotions.Generation(ctx, call, req.device.Generation); err != nil {
		return Envelope{}, requestError(err, 409, "frame_request_upload_conflict")
	}
	if req.imageError != nil {
		return Envelope{}, req.imageError
	}
	data, refused := canonicalImage(req.image)
	if refused != nil {
		return Envelope{}, refused
	}
	if s.Objects == nil {
		return Envelope{}, refusal(503, reasonUnavailable, "Frame object store unavailable")
	}
	key := TempPrefix + strings.ReplaceAll(s.NewID(), "-", "")
	object := Object{Owner: call.Tenant(), Key: key}
	if err := s.Requests.ReserveUpload(ctx, call, req.id, req.device, key, len(data)); err != nil {
		return Envelope{}, requestError(err, 409, "frame_request_upload_conflict")
	}
	if err := s.Objects.Put(ctx, call, object, data); err != nil {
		return Envelope{}, unavailable(err)
	}
	row, err := s.Requests.CommitUpload(ctx, call, req.id, req.device, key, len(data))
	if err != nil {
		replay, readErr := s.Requests.Status(ctx, call, req.id, req.device.Generation)
		if readErr == nil && (replay.State == Uploaded || replay.State == Attached) && replay.Storage != nil && *replay.Storage == key {
			return Envelope{Request: replay}, nil
		}
	}
	return Envelope{Request: row}, requestError(err, 409, "frame_request_upload_conflict")
}

func (s service) promote(ctx context.Context, call apix.Call, req promotionInput) (Envelope, error) {
	if s.Objects == nil {
		return Envelope{}, refusal(503, reasonUnavailable, "Frame object store unavailable")
	}
	row, err := s.Promotions.ReservePromotion(ctx, call, req.id, req.promotion)
	if err != nil || row.State == Attached {
		return Envelope{Request: row}, requestError(err, 409, "frame_request_promotion_conflict")
	}
	old := Object{Owner: call.Tenant(), Key: *row.Storage}
	next := Object{Owner: call.Tenant(), Key: PermanentPrefix + strings.TrimPrefix(req.id, "frame-")}
	if copyErr := s.Objects.Copy(ctx, call, old, next); copyErr != nil {
		replay, readErr := s.Requests.Status(ctx, call, req.id, req.promotion.Generation)
		if readErr == nil && replay.State == Attached && replay.Storage != nil && *replay.Storage == next.Key {
			return Envelope{Request: replay}, nil
		}
		return Envelope{}, unavailable(copyErr)
	}
	row, err = s.Promotions.Attach(ctx, call, req.id, req.promotion, next.Key)
	if err != nil {
		return Envelope{}, requestError(err, 409, "frame_request_promotion_conflict")
	}
	if s.Objects.Delete(ctx, call, old) == nil {
		if err := s.Promotions.AcknowledgeCleanup(ctx, call, old.Key); err != nil {
			return Envelope{}, unavailable(err)
		}
	}
	return Envelope{Request: row}, nil
}

func decodePhoto(in apix.Input) (photoInput, *apix.Error) {
	id, err := conversationID(in)
	if err != nil {
		return photoInput{}, err
	}
	photo, err := pathID(in, "photo_id")
	return photoInput{id, photo}, err
}

func (s service) photo(ctx context.Context, call apix.Call, req photoInput) (apix.Output, error) {
	missing := refusal(404, reasonMissing, "Photo not found")
	if s.Objects == nil {
		return apix.Output{}, missing
	}
	key, contentType, err := s.Promotions.Photo(ctx, call, req.conversation, req.id)
	if err != nil {
		if errors.Is(err, ErrMarkers) {
			return apix.Output{}, refusal(503, reasonUnavailable, "Photo temporarily unavailable")
		}
		if errors.Is(err, context.Canceled) {
			return apix.Output{}, err
		}
		return apix.Output{}, missing
	}
	raw, err := s.Objects.Read(ctx, call, Object{Owner: call.Tenant(), Key: key})
	if err != nil || len(raw) == 0 || len(raw) > MaxUploadBytes {
		return apix.Output{}, missing
	}
	return apix.Output{Raw: raw, Header: map[string]string{"Content-Type": contentType}}, nil
}
