package appsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"net/url"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Thumbnails writes to one configured bucket.
type Thumbnails struct {
	Docs         *docstore.Store
	Client       *cloudhttp.Client
	Token        cloudhttp.Token
	Base, Bucket string
}

// UploadThumbnail sends cache metadata and bytes in the same GCS request.
func (s Thumbnails) UploadThumbnail(ctx context.Context, c apix.Call, id string, data []byte) (string, error) {
	if s.Client == nil || s.Bucket == "" {
		return "", errors.New("thumbnail storage unavailable")
	}
	uid, err := tenant(c)
	if err != nil {
		return "", err
	}
	if err = s.Docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return "", err
	}
	name := id + ".jpg"
	var buf bytes.Buffer
	writer := multipart.NewWriter(&buf)
	meta, err := writer.CreatePart(textproto.MIMEHeader{"Content-Type": {"application/json; charset=UTF-8"}})
	if err != nil {
		return "", err
	}
	if err = json.NewEncoder(meta).Encode(map[string]string{"name": name, "cacheControl": "public, no-cache", "contentType": "image/jpeg"}); err != nil {
		return "", err
	}
	part, err := writer.CreatePart(textproto.MIMEHeader{"Content-Type": {"image/jpeg"}})
	if err != nil {
		return "", err
	}
	if _, err = part.Write(data); err != nil {
		return "", err
	}
	if err = writer.Close(); err != nil {
		return "", err
	}
	bucket := url.PathEscape(s.Bucket)
	req := cloudhttp.Request{Method: http.MethodPost, Path: "/upload/storage/v1/b/" + bucket + "/o?uploadType=multipart", ContentType: "multipart/related; boundary=" + writer.Boundary(), Token: s.Token, Body: buf.Bytes(), Limit: 1 << 20}
	if _, err = s.Client.Do(ctx, req); err != nil {
		return "", err
	}
	return s.Base + "/" + bucket + "/" + name, nil
}
