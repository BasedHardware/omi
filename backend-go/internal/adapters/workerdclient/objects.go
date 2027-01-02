package workerdclient

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Object pins the exact immutable GCS generation.
type Object struct {
	URI        string `json:"uri"`
	Generation int64  `json:"generation"`
}

// Objects owns owner-bound decryption and create-only encrypted result staging.
type Objects interface {
	Fetch(context.Context, string, string, Object, int64) ([]byte, error)
	Stage(context.Context, string, string, []byte) (Object, error)
}

// SessionObjects mirrors batchobjects.SessionObjects without forging a queue scope.
type SessionObjects struct {
	service           *gcs.ObjectsService
	bucket, namespace string
	codec             crypt.Codec
}

// NewSessionObjects restricts all reads and writes to a single staging namespace.
func NewSessionObjects(service *gcs.ObjectsService, bucket, namespace, secret string) (*SessionObjects, error) {
	if service == nil || bucket == "" || namespace == "" || namespace == "." || namespace == ".." || strings.ContainsAny(bucket+namespace, "/\\?#\r\n") || crypt.Check(secret) != nil {
		return nil, errors.New("invalid session object configuration")
	}
	return &SessionObjects{service, bucket, namespace, crypt.New(secret)}, nil
}

func (s *SessionObjects) prefix(owner, key string) (string, error) {
	if len(key) != 64 || strings.Trim(key, "0123456789abcdef") != "" || owner == "" {
		return "", errors.New("invalid session binding")
	}
	return fmt.Sprintf("batch-pipeline/%s/session-staging/owners/%x/%s/", s.namespace, sha256.Sum256([]byte(owner)), key), nil
}

// Fetch limits ciphertext before allocating, then verifies the authenticated chunk binding.
func (s *SessionObjects) Fetch(ctx context.Context, owner, key string, ref Object, size int64) ([]byte, error) {
	prefix, err := s.prefix(owner, key)
	held := strings.Replace(prefix, "/session-staging/owners/", "/session-held/owners/", 1)
	if ref.URI == "gs://"+s.bucket+"/"+held+"audio" {
		prefix = held
	}
	if err != nil || ref.URI != "gs://"+s.bucket+"/"+prefix+"audio" || ref.Generation <= 0 || size <= 44 || size > 1800*32000+44 {
		return nil, errors.New("invalid session audio reference")
	}
	ctx, stop := context.WithTimeout(ctx, 30*time.Second)
	defer stop()
	resp, err := s.service.Get(s.bucket, prefix+"audio").Generation(ref.Generation).IfGenerationMatch(ref.Generation).Context(ctx).Download()
	if err != nil {
		return nil, errors.New("audio fetch failed")
	}
	binding := []byte("audio:" + key + ":")
	limit := int64(base64.StdEncoding.EncodedLen(int(size) + len(binding) + 28))
	sealed, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if closeErr := resp.Body.Close(); err != nil || closeErr != nil || int64(len(sealed)) != limit {
		return nil, errors.New("invalid encrypted audio size")
	}
	plain, err := s.codec.Open(owner, string(sealed))
	data, ok := bytes.CutPrefix(plain, binding)
	if err != nil || !ok || int64(len(data)) != size {
		return nil, errors.New("invalid encrypted audio binding")
	}
	return data, nil
}

// Stage writes a fresh encrypted object. Only workerd can commit its receipt.
func (s *SessionObjects) Stage(ctx context.Context, owner, key string, payload []byte) (Object, error) {
	prefix, err := s.prefix(owner, key)
	if err != nil || len(payload) == 0 || len(payload) > 4<<20 {
		return Object{}, errors.New("invalid result")
	}
	sealed, err := s.codec.Seal(owner, append([]byte("result:"+key+":"), payload...))
	if err != nil {
		return Object{}, errors.New("result encryption failed")
	}
	var nonce [16]byte
	rand.Read(nonce[:])
	name := prefix + "results/" + hex.EncodeToString(nonce[:])
	ctx, stop := context.WithTimeout(ctx, 30*time.Second)
	defer stop()
	obj := &gcs.Object{Name: name, ContentType: "application/octet-stream"}
	created, err := s.service.Insert(s.bucket, obj).IfGenerationMatch(0).Media(strings.NewReader(sealed), googleapi.ChunkSize(0)).Context(ctx).Do()
	if err != nil || created == nil || created.Generation <= 0 {
		return Object{}, errors.New("result staging failed")
	}
	return Object{"gs://" + s.bucket + "/" + name, created.Generation}, nil
}
