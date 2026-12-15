// Package gcsstore implements private GCS object access and V4 signing.
package gcsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Config binds one bucket and a principal capable of RSA-SHA256 signing.
type Config struct {
	Endpoint      cloudhttp.Config
	Token         cloudhttp.Token
	Clock         clock.Clock
	Bucket, Email string
	SignBlob      func(context.Context, []byte) ([]byte, error)
}

// Store is scoped to a single bucket.
type Store struct {
	cfg    Config
	client *cloudhttp.Client
	root   string
}

var _ screenframes.Objects = (*Store)(nil)

// New requires explicit storage and signing credentials.
func New(cfg Config) (*Store, error) {
	if !screenframes.Opaque(cfg.Bucket) || cfg.Email == "" || cfg.SignBlob == nil || cfg.Token == nil || cfg.Clock == nil {
		return nil, errors.New("gcs: incomplete config")
	}
	c, err := cloudhttp.New(cfg.Endpoint)
	if err != nil {
		return nil, err
	}
	return &Store{cfg, c, "/storage/v1/b/" + url.PathEscape(cfg.Bucket) + "/o"}, nil
}

func (s *Store) request(ctx context.Context, method, path string, data []byte, content string, limit int64) ([]byte, error) {
	return s.client.Do(ctx, cloudhttp.Request{Method: method, Path: path, Body: data, ContentType: content, Token: s.cfg.Token, Limit: limit})
}

// Exists checks metadata without downloading bytes.
func (s *Store) Exists(ctx context.Context, key string) (bool, error) {
	_, err := s.request(ctx, http.MethodGet, s.root+"/"+url.PathEscape(key)+"?fields=name", nil, "", 65536)
	if cloudhttp.Status(err, http.StatusNotFound) {
		return false, nil
	}
	return err == nil, err
}

// Recordings adapts a recording bucket to conversation media lookup.
type Recordings struct{ Bucket *Store }

// Exists looks for the owner's WAV file.
func (r Recordings) Exists(ctx context.Context, owner, id string) (bool, error) {
	if !screenframes.Opaque(owner) || !screenframes.Opaque(id) {
		return false, errors.New("gcs: invalid recording")
	}
	return r.Bucket.Exists(ctx, owner+"/"+id+".wav")
}

// List returns the names under a prefix across bounded pages.
func (s *Store) List(ctx context.Context, prefix string) ([]string, error) {
	var names []string
	q := url.Values{"prefix": {prefix}, "fields": {"nextPageToken,items(name)"}}
	for range 100 {
		body, err := s.request(ctx, http.MethodGet, s.root+"?"+q.Encode(), nil, "", 1<<20)
		if err != nil {
			return nil, err
		}
		var page struct {
			Items []struct {
				Name string `json:"name"`
			} `json:"items"`
			Next string `json:"nextPageToken"`
		}
		if err = json.Unmarshal(body, &page); err != nil {
			return nil, err
		}
		for _, item := range page.Items {
			if !strings.HasPrefix(item.Name, prefix) {
				return nil, errors.New("gcs: unexpected object prefix")
			}
			names = append(names, item.Name)
		}
		if page.Next == "" {
			return names, nil
		}
		q.Set("pageToken", page.Next)
	}
	return nil, cloudhttp.ErrLimit
}

// Download returns the object's bytes, capped at the frame upload limit.
func (s *Store) Download(ctx context.Context, key string) ([]byte, error) {
	return s.request(ctx, http.MethodGet, s.root+"/"+url.PathEscape(key)+"?alt=media", nil, "", screenframes.MaxUploadBytes)
}

// Open supplies a private diagnostics reader.
func (s *Store) Open(ctx context.Context, call apix.Call, key string) (io.ReadCloser, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	raw, err := s.Download(ctx, key)
	if cloudhttp.Status(err, http.StatusNotFound) {
		return nil, supportadmin.ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return io.NopCloser(bytes.NewReader(raw)), nil
}

// Upload creates an object without replacing existing bytes. Only an identical retry succeeds.
func (s *Store) Upload(ctx context.Context, key, contentType string, data []byte) error {
	if len(data) > screenframes.MaxUploadBytes {
		return cloudhttp.ErrLimit
	}
	if contentType == "" {
		contentType = "application/octet-stream"
	}
	path := "/upload" + s.root + "?uploadType=media&ifGenerationMatch=0&name=" + url.QueryEscape(key)
	_, err := s.request(ctx, http.MethodPost, path, data, contentType, 65536)
	if !cloudhttp.Status(err, http.StatusPreconditionFailed) {
		return err
	}
	prior, readErr := s.Download(ctx, key)
	if readErr != nil {
		return readErr
	}
	if !bytes.Equal(prior, data) {
		return err
	}
	return nil
}

func objectKey(call apix.Call, o screenframes.Object) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	if !screenframes.Opaque(o.Owner) || !screenframes.Opaque(o.Key) {
		return "", errors.New("gcs: invalid object")
	}
	if o.Conversation != "" && screenframes.Opaque(o.Conversation) {
		return o.Owner + "/" + o.Conversation + "/" + o.Key + ".jpg", nil
	}
	if o.Conversation != "" || o.Owner != call.Tenant() {
		return "", errors.New("gcs: invalid owner")
	}
	return o.Owner + "/" + o.Key + ".jpg", nil
}

// Put creates normalized JPEG pixels.
func (s *Store) Put(ctx context.Context, call apix.Call, o screenframes.Object, data []byte) error {
	key, err := objectKey(call, o)
	if err != nil {
		return err
	}
	if o.Owner != call.Tenant() {
		return errors.New("gcs: invalid write owner")
	}
	return s.Upload(ctx, key, "image/jpeg", data)
}

// Read retrieves frame pixels.
func (s *Store) Read(ctx context.Context, call apix.Call, o screenframes.Object) ([]byte, error) {
	key, err := objectKey(call, o)
	if err != nil {
		return nil, err
	}
	if o.Owner != call.Tenant() {
		return nil, errors.New("gcs: invalid read owner")
	}
	return s.Download(ctx, key)
}

// Copy promotes a temporary image with create-only retry semantics.
func (s *Store) Copy(ctx context.Context, call apix.Call, from, to screenframes.Object) error {
	raw, err := s.Read(ctx, call, from)
	if err != nil {
		return err
	}
	return s.Put(ctx, call, to, raw)
}

func thumb(key string) string { return strings.TrimSuffix(key, ".jpg") + "_thumb.jpg" }

// Delete is idempotent and includes the thumbnail for screenshots.
func (s *Store) Delete(ctx context.Context, call apix.Call, o screenframes.Object) error {
	key, err := objectKey(call, o)
	if err != nil {
		return err
	}
	if o.Owner != call.Tenant() {
		return errors.New("gcs: invalid delete owner")
	}
	keys := []string{key}
	if o.Conversation != "" {
		keys = append(keys, thumb(key))
	}
	for _, name := range keys {
		if err = s.DeleteObject(ctx, name); err != nil {
			return err
		}
	}
	return nil
}

// DeleteObject removes a single blob, treating absence as success.
func (s *Store) DeleteObject(ctx context.Context, key string) error {
	_, err := s.request(ctx, http.MethodDelete, s.root+"/"+url.PathEscape(key), nil, "", 65536)
	if cloudhttp.Status(err, http.StatusNotFound) {
		return nil
	}
	return err
}
