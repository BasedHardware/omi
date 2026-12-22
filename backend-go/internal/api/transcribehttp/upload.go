package transcribehttp

import (
	"bytes"
	"context"
	"errors"
	"io"
	"mime"
	"mime/multipart"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const maxPart = 50 << 20
const embeddingFailure apix.Reason = "embedding_failure"

func invalid(detail string) *apix.Error {
	return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: detail}
}

func missingFile() *apix.Error {
	return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "file"}, Msg: "Field required"})
}

func decodeFile(in apix.Input) ([]byte, *apix.Error) {
	kind, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || kind != "multipart/form-data" {
		return nil, missingFile()
	}
	if params["boundary"] == "" {
		return nil, invalid("Missing boundary in multipart.")
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	var file []byte
	issue := missingFile()
	for {
		part, err := reader.NextRawPart()
		if errors.Is(err, io.EOF) {
			return file, issue
		}
		if err != nil {
			return nil, invalid("There was an error parsing the body")
		}
		data, err := io.ReadAll(io.LimitReader(part, maxPart+1))
		if err != nil {
			return nil, invalid("There was an error parsing the body")
		}
		if len(data) > maxPart {
			return nil, invalid("Part exceeded maximum size of 51200KB.")
		}
		_, fields, parseErr := mime.ParseMediaType(part.Header.Get("Content-Disposition"))
		name, ok := fields["name"]
		if parseErr != nil || !ok {
			return nil, invalid(`The Content-Disposition header field "name" must be provided.`)
		}
		if name != "file" {
			continue
		}
		if _, ok := fields["filename"]; !ok {
			issue = apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body", "file"}, Msg: "Value error, Expected UploadFile, received: <class 'str'>", Input: string(data)})
			continue
		}
		file, issue = data, nil
	}
}

func (p Ports) upload(ctx context.Context, c apix.Call, file []byte) (object, error) {
	rate, seconds, err := p.Audio.Inspect(ctx, c, file)
	if err != nil {
		return nil, invalid("Invalid audio file: must be a valid 16kHz WAV.")
	}
	if rate != 16000 {
		return nil, invalid("Invalid codec, must be opus 16khz.")
	}
	if seconds < 5 || seconds > 180 {
		return nil, invalid("Audio duration is invalid (must be 5-180 seconds)")
	}
	wav, duration, empty, err := p.Audio.VAD(ctx, c, file)
	if err != nil {
		return nil, err
	}
	if empty {
		return nil, invalid("Audio is empty")
	}
	if duration != 0 {
		duration += 5
	}
	vector, err := p.Audio.Embedding(ctx, c, wav)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: embeddingFailure, Detail: "Failed to extract speaker embedding"}
	}
	records := p.Records(ctx, c)
	if err = records.SaveEmbedding(vector); err != nil {
		return nil, &apix.Error{Status: 503, Reason: embeddingFailure, Detail: "Failed to store speaker embedding"}
	}
	url, err := p.Storage.Upload(ctx, c, mainPath(c), wav)
	if err != nil {
		return nil, err
	}
	records.SaveDuration(duration)
	return object{"url": url}, nil
}
