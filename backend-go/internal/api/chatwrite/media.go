package chatwrite

import (
	"bytes"
	"cmp"
	"context"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"path"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func multipartData(in apix.Input, limit int64) ([]Upload, string, error) {
	_, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || params["boundary"] == "" {
		return nil, "", invalid("missing", "files")
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	var files []Upload
	var language string
	for {
		part, err := reader.NextPart()
		if errors.Is(err, io.EOF) {
			return files, language, nil
		}
		if err != nil {
			return nil, "", invalid("value_error", "files")
		}
		data, err := io.ReadAll(io.LimitReader(part, limit+1))
		if err != nil {
			return nil, "", err
		}
		if int64(len(data)) > limit || len(files) >= 500 {
			return nil, "", &apix.Error{Status: 413, Reason: refused, Detail: "File too large"}
		}
		switch part.FormName() {
		case "language":
			language = string(data)
		case "files":
			name := path.Base(strings.ReplaceAll(part.FileName(), "\\", "/"))
			if name == "." || name == ".." || name == "/" {
				return nil, "", badFilename(limit, len(files))
			}
			files = append(files, Upload{Name: name, MIME: part.Header.Get("Content-Type"), Data: data})
		}
	}
}

func (p Ports) upload(v2 bool) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		files, _, err := multipartData(in, 50<<20)
		if err != nil {
			return apix.Output{}, err
		}
		if len(files) == 0 {
			return apix.Output{}, invalid("missing", "files")
		}
		rows := make([]Fields, len(files))
		for i, file := range files {
			op := c.Operation("upload:" + strconv.Itoa(i))
			a, uploadErr := p.Blobs.Upload(ctx, c, op, file, v2)
			if uploadErr != nil {
				return apix.Output{}, uploadErr
			}
			rows[i] = Fields{"id": uuid(op), "name": a.Name, "mime_type": a.MIME, "thumbnail": a.Thumbnail, "openai_file_id": a.ProviderID, "created_at": p.Clock.Now().UTC(), "video": a.Video}
		}
		saved, err := p.Sessions.SaveFiles(ctx, c, rows)
		if err != nil {
			return apix.Output{}, err
		}
		for i, row := range saved {
			saved[i], err = p.clientFile(ctx, c, row)
			if err != nil {
				return apix.Output{}, err
			}
		}
		return apix.Output{Body: saved}, nil
	}
}

func (p Ports) clientFile(ctx context.Context, c apix.Call, row Fields) (Fields, error) {
	view := Fields{"thumb_name": ""}
	for _, key := range []string{"id", "name", "thumbnail", "mime_type", "openai_file_id", "created_at"} {
		view[key] = row[key]
	}
	view["video"] = nil
	if video, ok := row["video"].(Fields); ok && video != nil {
		view["video"] = Fields{"duration_seconds": video["duration_seconds"]}
	}
	if thumb, ok := row["thumbnail"].(string); ok && thumb != "" {
		signed, err := p.Blobs.Sign(ctx, c, thumb)
		if err != nil {
			return nil, err
		}
		view["thumbnail"] = signed
	}
	return view, nil
}

func keywords(raw string) []string {
	seen := map[string]bool{}
	var list []string
	for word := range strings.SplitSeq(raw, ",") {
		word = strings.TrimSpace(word)
		key := strings.ToLower(word)
		if n := utf8.RuneCountInString(word); n < 2 || n > 80 || seen[key] {
			continue
		}
		list = append(list, word)
		seen[key] = true
		if len(list) == 100 {
			break
		}
	}
	return list
}

func (p Ports) transcribe(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	req := AudioRequest{Operation: c.Operation("transcribe"), Platform: in.Header("X-App-Platform")}
	if strings.Contains(in.Header("Content-Type"), "application/octet-stream") {
		if len(in.Body) > 200000000 {
			return fail(413, "Body too large (max 200000000 bytes)")
		}
		rate, e := strconv.Atoi(cmp.Or(query(in, "sample_rate"), "16000"))
		channels, err := strconv.Atoi(cmp.Or(query(in, "channels"), "1"))
		if e != nil || err != nil || rate < 8000 || rate > 48000 || channels < 1 || channels > 2 {
			return fail(400, Fields{"error": "stt_invalid_input", "outcome": "invalid_input", "provider": "unknown", "retryable": false, "message": "The audio input is invalid."})
		}
		req.SampleRate, req.Channels, req.PCM = rate, channels, in.Body
		req.Language = query(in, "language")
		req.Encoding = cmp.Or(query(in, "encoding"), "linear16")
		req.Keywords = keywords(query(in, "keywords"))
	} else {
		files, lang, err := multipartData(in, 200<<20)
		if err != nil {
			return apix.Output{}, err
		}
		if len(files) == 0 {
			return fail(400, "No files provided")
		}
		req.Files, req.Language = files, lang
	}
	result, err := p.Services.Transcribe(ctx, c, req)
	return apix.Output{Body: result}, err
}

func badFilename(limit int64, index int) error {
	if limit == 200<<20 {
		return &apix.Error{Status: 400, Reason: refused, Detail: "Each uploaded file must have a filename"}
	}
	return invalid("value_error", "files", index)
}
