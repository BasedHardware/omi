// Package batchobjects stages and removes owner-scoped session audio.
package batchobjects

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"net/url"
	"slices"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"
)

var (
	// ErrObjectRef indicates an invalid or out-of-scope object reference.
	ErrObjectRef = errors.New("batch objects: invalid reference")
	// ErrStorageCall indicates a failed staging storage operation.
	ErrStorageCall = errors.New("batch objects: storage call failed")
)

// Store holds the staging bucket client and namespace.
type Store struct {
	Objects   *gcs.ObjectsService
	Bucket    string
	Namespace string
}

type address struct {
	bucket string
	name   string
}

func hashID(id string) string {
	digest := sha256.Sum256([]byte(id))
	return hex.EncodeToString(digest[:])
}

func parseRef(uri string) (address, string, error) {
	u, err := url.Parse(uri)
	if err != nil || u.Scheme != "gs" || u.User != nil || u.Host == "" || u.Port() != "" ||
		u.RawQuery != "" || u.ForceQuery || !strings.HasPrefix(u.Path, "/") {
		return address{}, "", ErrObjectRef
	}
	name := strings.TrimPrefix(u.Path, "/")
	if name == "" || strings.ContainsAny(name, "\\\x00\r\n") {
		return address{}, "", ErrObjectRef
	}
	parts := strings.Split(strings.TrimSuffix(name, "/"), "/")
	if slices.Contains(parts, ".") || slices.Contains(parts, "..") || slices.Contains(parts, "") {
		return address{}, "", ErrObjectRef
	}
	return address{bucket: u.Host, name: name}, u.Fragment, nil
}

func (s Store) deleteGeneration(ctx context.Context, loc address, generation int64, staleOK bool) error {
	if s.Objects == nil || generation <= 0 {
		return ErrObjectRef
	}
	err := s.Objects.Delete(loc.bucket, loc.name).Generation(generation).IfGenerationMatch(generation).Context(ctx).Do()
	if err == nil {
		return nil
	}
	if failure, ok := errors.AsType[*googleapi.Error](err); ok {
		if failure.Code == http.StatusNotFound || (staleOK && failure.Code == http.StatusPreconditionFailed) {
			return nil
		}
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	return ErrStorageCall
}
