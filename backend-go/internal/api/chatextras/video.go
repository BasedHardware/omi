package chatextras

import (
	"bytes"
	"context"
	"encoding/json"
	"image/jpeg"
	"image/png"
	"io"
	"math"
	"mime"
	"mime/multipart"
	"path"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Frames contains bounded, in-memory samples. Audio is never spooled.
type Frames struct {
	Name     string
	Images   [][]byte
	Times    []float64
	Duration float64
	Audio    []byte
}

// Upload is the private digest returned by the media pipeline.
type Upload struct {
	Name, SheetID, Thumbnail, StripID, Transcript string
	Duration                                      float64
	SheetTimes, StripTimes                        []float64
	Columns, Width, Height, Size                  int
}

// File assigns identity and timestamp once.
type File struct {
	Upload
	ID      string
	Created time.Time
}

// Media separates transient processing, signing and orphan cleanup from persistence.
type Media interface {
	Upload(context.Context, apix.Call, Frames) (Upload, error)
	Sign(context.Context, apix.Call, string) (string, error)
	Delete(context.Context, apix.Call, Upload) error
}

type form struct {
	frames       Frames
	fields       map[string]string
	files, count int
}

func (f *form) part(part *multipart.Part) apix.Output {
	key := part.FormName()
	blob, err := io.ReadAll(io.LimitReader(part, (20<<20)+1))
	if err != nil || len(blob) > 20<<20 {
		return detail(400, "Part exceeded maximum size of 20480KB.")
	}
	_, params, parseErr := mime.ParseMediaType(part.Header.Get("Content-Disposition"))
	if parseErr != nil {
		return invalid("")
	}
	if _, file := params["filename"]; file {
		f.files++
		if f.files > 49 {
			return detail(400, "Too many files. Maximum number of files is 49.")
		}
		switch key {
		case "frames":
			f.frames.Images = append(f.frames.Images, blob)
		case "audio":
			f.frames.Audio = blob
		}
	} else {
		f.count++
		if f.count > 3 {
			return detail(400, "Too many fields. Maximum number of fields is 3.")
		}
		if key == "audio" || key == "frames" {
			return invalid(key)
		}
		f.fields[key] = string(blob)
	}
	return apix.Output{}
}

func (f *form) parse(in apix.Input) apix.Output {
	if len(in.Body) > 32<<20 {
		return detail(400, "Request body too large")
	}
	kind, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || kind != "multipart/form-data" {
		return detail(415, "Upload the file as multipart/form-data.")
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	f.fields = map[string]string{}
	for {
		part, e := reader.NextRawPart()
		if e == io.EOF {
			break
		}
		if e != nil {
			return detail(400, "Invalid multipart upload")
		}
		if out := f.part(part); out.Status != 0 {
			return out
		}
	}
	return apix.Output{}
}

func (f *form) validate() apix.Output {
	raw, name := f.fields["frame_times"], f.fields["name"]
	d, err := strconv.ParseFloat(strings.TrimSpace(f.fields["duration_seconds"]), 64)
	if err != nil || math.IsNaN(d) || d < 0 || d > 36000 {
		return invalid("duration_seconds")
	}
	if len(f.frames.Images) == 0 {
		return invalid("frames")
	}
	if raw == "" || length(raw) > 4096 {
		return invalid("frame_times")
	}
	if length(name) > 255 {
		return invalid("name")
	}
	f.frames.Duration = d
	f.frames.Name = path.Base(name)
	if f.frames.Name == "." || f.frames.Name == "/" {
		f.frames.Name = "video.mov"
	}
	return f.times(raw)
}

func (f *form) times(raw string) apix.Output {
	var values any
	if json.Unmarshal([]byte(raw), &values) != nil {
		return detail(400, "frame_times must be a JSON array of seconds")
	}
	list, ok := values.([]any)
	if !ok || len(list) != len(f.frames.Images) {
		return detail(400, "frame_times must list one time per frame")
	}
	for _, v := range list {
		n, number := v.(float64)
		if !number {
			return detail(400, "frame_times must list one time per frame")
		}
		if n < 0 || n > 36000 {
			return detail(400, "frame_times must be seconds within the clip")
		}
		f.frames.Times = append(f.frames.Times, n)
	}
	if len(list) > 48 {
		return detail(400, "Send at most 48 frames")
	}
	for _, b := range f.frames.Images {
		if len(b) > 512<<10 {
			return detail(400, "Each frame must be 512 KB or smaller")
		}
	}
	return apix.Output{}
}

func (p Ports) video(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var f form
	if o := f.parse(in); o.Status != 0 {
		return o, nil
	}
	if o := p.limit(ctx, c, "file:upload", 40, 3600, false); o.Status != 0 {
		return o, nil
	}
	if o := f.validate(); o.Status != 0 {
		return o, nil
	}
	if !f.frames.readable() {
		return response(unreadable())
	}
	id, err := p.Store.NewID()
	if err != nil {
		return apix.Output{}, err
	}
	u, err := p.Media.Upload(ctx, c, f.frames)
	if err != nil {
		return response(unreadable())
	}
	file := File{Upload: u, Created: p.Clock.Now().UTC().Truncate(time.Microsecond), ID: id}
	if err = p.Store.SaveVideo(ctx, c, file); err != nil {
		if cleanup := p.Media.Delete(ctx, c, u); cleanup != nil {
			return apix.Output{}, cleanup
		}
		return apix.Output{}, err
	}
	thumb, signErr := p.Media.Sign(ctx, c, u.Thumbnail)
	if signErr != nil {
		thumb = ""
	}
	return response(reply(200, []object{{"id": file.ID, "name": u.Name, "thumbnail": thumb, "mime_type": "image/jpeg", "openai_file_id": u.SheetID, "created_at": file.Created, "video": object{"duration_seconds": u.Duration}}}))
}

func unreadable() apix.Output {
	return detail(400, "Couldn't read that video. Try a different clip, or send a screenshot.")
}

// Enforce canvas bounds before decoding pixels. The digest port owns image transforms.
func (f Frames) readable() bool {
	for i, b := range f.Images {
		if f.Duration > 0 {
			f.Times[i] = min(f.Duration, f.Times[i])
		}
		if i > 0 && f.Times[i] < f.Times[i-1] {
			return false
		}
		config, err := jpeg.DecodeConfig(bytes.NewReader(b))
		if err != nil {
			config, err = png.DecodeConfig(bytes.NewReader(b))
		}
		if err != nil || config.Height <= 0 || config.Width <= 0 || config.Width > 2048*2048/config.Height {
			return false
		}
	}
	return true
}
