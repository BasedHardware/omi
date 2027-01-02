package apiddiff

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"mime/multipart"
	"strings"
)

// Payload is one request body. Exactly one of JSON, Base64 and Multipart is set. Base64 carries
// any bytes, including an encrypted envelope.
type Payload struct {
	JSON        json.RawMessage `json:"json"`
	Base64      *string         `json:"base64"`
	ContentType string          `json:"content_type"`
	Multipart   []Part          `json:"multipart"`
}

// Part is one multipart/form-data field, or a file when Filename is set.
type Part struct {
	Name        string  `json:"name"`
	Filename    string  `json:"filename"`
	ContentType string  `json:"content_type"`
	Value       string  `json:"value"`
	Base64      *string `json:"base64"`
}

var errPayload = errors.New("body needs exactly one of json, base64 or multipart")

// Encode returns the media type and the exact bytes both servers receive.
func (p Payload) Encode() (media string, body []byte, err error) {
	kinds := 0
	for _, set := range []bool{p.JSON != nil, p.Base64 != nil, p.Multipart != nil} {
		if set {
			kinds++
		}
	}
	if kinds != 1 || strings.ContainsAny(p.ContentType, "\r\n") {
		return "", nil, errPayload
	}
	switch {
	case p.JSON != nil:
		return orDefault(p.ContentType, "application/json"), p.JSON, nil
	case p.Base64 != nil:
		body, err = base64.StdEncoding.DecodeString(*p.Base64)
		return orDefault(p.ContentType, "application/octet-stream"), body, err
	}
	if p.ContentType != "" || len(p.Multipart) == 0 {
		return "", nil, errors.New("multipart needs parts and sets its own content type")
	}
	return encodeParts(p.Multipart)
}

// encodeParts keeps the parts in order. The boundary is a digest of them, so a case always
// sends the same bytes.
func encodeParts(parts []Part) (media string, body []byte, err error) {
	seed, err := json.Marshal(parts)
	if err != nil {
		return "", nil, err
	}
	sum := sha256.Sum256(seed)
	var out bytes.Buffer
	w := multipart.NewWriter(&out)
	if err = w.SetBoundary("apiddiff-" + hex.EncodeToString(sum[:16])); err != nil {
		return "", nil, err
	}
	for _, part := range parts {
		if err = writePart(w, part); err != nil {
			return "", nil, err
		}
	}
	if err = w.Close(); err != nil {
		return "", nil, err
	}
	return w.FormDataContentType(), out.Bytes(), nil
}

func writePart(w *multipart.Writer, part Part) error {
	if part.Name == "" || strings.ContainsAny(part.Name+part.Filename+part.ContentType, "\r\n") || part.Base64 != nil && part.Value != "" {
		return errors.New("a part needs a name, single-line metadata and one of value or base64")
	}
	data := []byte(part.Value)
	if part.Base64 != nil {
		var err error
		if data, err = base64.StdEncoding.DecodeString(*part.Base64); err != nil {
			return err
		}
	}
	quote := strings.NewReplacer(`\`, `\\`, `"`, `\"`)
	disposition := `form-data; name="` + quote.Replace(part.Name) + `"`
	media := part.ContentType
	if part.Filename != "" {
		disposition += `; filename="` + quote.Replace(part.Filename) + `"`
		media = orDefault(media, "application/octet-stream")
	}
	header := map[string][]string{"Content-Disposition": {disposition}}
	if media != "" {
		header["Content-Type"] = []string{media}
	}
	out, err := w.CreatePart(header)
	if err != nil {
		return err
	}
	_, err = out.Write(data)
	return err
}

func orDefault(value, fallback string) string {
	if value == "" {
		return fallback
	}
	return value
}
