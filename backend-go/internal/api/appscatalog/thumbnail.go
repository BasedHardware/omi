package appscatalog

import (
	"bytes"
	"context"
	"io"
	"mime"
	"mime/multipart"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const imageLimit = 10 << 20

// ThumbnailStore saves the submitted bytes with the generated JPEG object name.
type ThumbnailStore interface {
	UploadThumbnail(context.Context, apix.Call, string, []byte) (string, error)
}

// ThumbnailUnit accepts one app image. A repeated file field uses the final part.
func ThumbnailUnit(store ThumbnailStore, clk clock.Clock, random func([]byte) (int, error)) apix.Unit {
	p := policy(true, apix.EffectMutation, "Content-Type")
	p.AuthActivity = apix.AuthWithActivityHooks
	p.MaxBodyBytes = imageLimit + (64 << 10)
	handle := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		data, issue := thumbnailFile(in)
		if issue != nil {
			return apix.Output{}, issue
		}
		var entropy [10]byte
		if n, err := random(entropy[:]); err != nil || n != len(entropy) {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		id := keyID(clk.Now(), entropy[:])
		location, err := store.UploadThumbnail(ctx, c, id, data)
		if err != nil {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		return apix.Output{Body: map[string]string{"thumbnail_id": id, "thumbnail_url": location}}, nil
	}
	return apix.Unit{Name: "app-thumbnails", Reasons: Reasons(), Routes: []apix.Route{{Method: "POST", Pattern: "/v1/app/thumbnails", Policy: p, Handle: handle}}}
}

func thumbnailFile(in apix.Input) ([]byte, *apix.Error) {
	issue := apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "file"}, Msg: "Field required"})
	kind, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || kind != "multipart/form-data" {
		return nil, issue
	}

	if params["boundary"] == "" {
		return nil, badUpload("Missing boundary in multipart.")
	}
	r := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	var data []byte
	var counts partCounts
	for {
		part, err := r.NextRawPart()
		if err == io.EOF {
			return data, issue
		}
		if err != nil {
			return nil, badUpload("Malformed multipart body")
		}
		name, file, value, bad := counts.read(part)
		if bad != nil {
			return nil, bad
		}
		if name == "file" {
			data, issue = value, nil
			if !file {
				issue = apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body", "file"}, Msg: "Value error, Expected UploadFile, received: <class 'str'>", Input: string(value)})
			}
		}
	}
}

type partCounts struct{ files, fields int }

func (n *partCounts) read(part *multipart.Part) (string, bool, []byte, *apix.Error) {
	_, meta, err := mime.ParseMediaType(part.Header.Get("Content-Disposition"))
	name, named := meta["name"]
	if err != nil || !named {
		return "", false, nil, badUpload(`The Content-Disposition header field "name" must be provided.`)
	}
	_, file := meta["filename"]
	if file {
		n.files++
	} else {
		n.fields++
	}
	if n.files > 1000 {
		return "", false, nil, badUpload("Too many files. Maximum number of files is 1000.")
	}
	if n.fields > 1000 {
		return "", false, nil, badUpload("Too many fields. Maximum number of fields is 1000.")
	}
	value, err := io.ReadAll(io.LimitReader(part, imageLimit+1))
	if err != nil {
		return "", false, nil, badUpload("Malformed multipart body")
	}
	if len(value) > imageLimit {
		return "", false, nil, badUpload("Part exceeded maximum size of 10240KB.")
	}

	return name, file, value, nil
}

func badUpload(detail string) *apix.Error { return refusal(400, apix.ReasonInvalidRequest, detail) }
