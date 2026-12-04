// Package batchobjects applies generation-specific batch artifact deletion.
package batchobjects

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"net/url"
	"slices"
	"strconv"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Storage failures carry a bounded cause.
var (
	ErrObjectRef        = errors.New("batch objects: invalid reference")
	ErrStorageCall      = errors.New("batch objects: storage call failed")
	ErrPrefixProgress   = errors.New("batch objects: deleted one page, prefix has more versions")
	ErrPrefixIncomplete = errors.New("batch objects: prefix cleanup incomplete")
)

const prefixPageSize = 64

// Store restricts batch-path deletes to Bucket and syncing-path deletes to SyncBucket.
type Store struct {
	Objects    *gcs.ObjectsService
	Bucket     string
	SyncBucket string
	Namespace  string
}

type address struct {
	bucket string
	name   string
}

var _ batch.Objects = Store{}
var _ batch.EraseObjects = Store{}

// Delete removes one retained generation while the job guard is live.
func (s Store) Delete(ctx context.Context, g queue.Guarded, artifact batch.Artifact) error {
	if err := g.Err(); err != nil {
		return err
	}
	return s.deleteArtifact(ctx, g.Tenant(), artifact)
}

// DeleteErased removes one pinned generation after the scope fence.
func (s Store) DeleteErased(ctx context.Context, a queue.Admitting, artifact batch.Artifact) error {
	if err := a.Err(); err != nil {
		return err
	}
	return s.deleteArtifact(ctx, a.Tenant(), artifact)
}

func (s Store) ownerRoot(owner string) string {
	return "batch-pipeline/" + s.Namespace + "/owners/" + hashID(owner) + "/"
}

func hashID(id string) string {
	digest := sha256.Sum256([]byte(id))
	return hex.EncodeToString(digest[:])
}

func (s Store) deleteArtifact(ctx context.Context, owner string, artifact batch.Artifact) error {
	ref := artifact.Object
	loc, fragment, err := parseRef(ref.URI)
	if err != nil || owner == "" || owner != artifact.Key.OwnerID || ref.Generation <= 0 ||
		strings.HasSuffix(loc.name, "/") || !s.owns(owner, loc) {
		return ErrObjectRef
	}
	if fragment != "" && fragment != strconv.FormatInt(ref.Generation, 10) {
		return ErrObjectRef
	}
	return s.deleteGeneration(ctx, loc, ref.Generation, true)
}

func (s Store) owns(owner string, loc address) bool {
	return (s.Namespace != "" && loc.bucket == s.Bucket && strings.HasPrefix(loc.name, s.ownerRoot(owner))) ||
		(loc.bucket == s.SyncBucket && strings.HasPrefix(loc.name, "syncing/"+owner+"/"))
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

// DeletePrefix deletes a bounded page of all object versions and demands a
// fresh empty listing before returning success. A retry starts at the prefix
// beginning, so deleting a page cannot skip objects through a stale cursor.
func (s Store) DeletePrefix(ctx context.Context, a queue.Admitting, scope batch.EraseScope, uri string) error {
	if err := a.Err(); err != nil {
		return err
	}
	loc, fragment, err := parseRef(uri)
	if err != nil || fragment != "" || a.Tenant() != scope.Owner.ID || batch.ValidateEraseScope(scope) != nil ||
		s.Objects == nil || !s.validPrefix(scope, loc) {
		return ErrObjectRef
	}
	deleted, err := s.deletePrefixPage(ctx, a, loc)
	if err != nil || !deleted {
		return err
	}
	items, err := s.firstVersions(ctx, a, loc)
	if err != nil {
		return err
	}
	if len(items) != 0 {
		return ErrPrefixProgress
	}
	return nil
}

func (s Store) validPrefix(scope batch.EraseScope, loc address) bool {
	if s.Namespace == "" || loc.bucket != s.Bucket || !strings.HasSuffix(loc.name, "/") {
		return false
	}
	root := s.ownerRoot(scope.Owner.ID) + "go/"
	if scope.Kind == batch.EraseAccount {
		return loc.name == root
	}
	suffix, found := strings.CutPrefix(loc.name, root)
	raw, relative, split := strings.Cut(suffix, "/")
	generation, err := strconv.ParseInt(raw, 10, 64)
	if !found || !split || err != nil || generation < 0 || raw != strconv.FormatInt(generation, 10) {
		return false
	}
	if scope.Kind == batch.EraseProtection {
		return generation < scope.PrivacyGeneration && relative == ""
	}
	return generation <= scope.PrivacyGeneration && validUnitPrefix(scope, relative)
}

func validUnitPrefix(scope batch.EraseScope, relative string) bool {
	raw, unit, found := strings.Cut(relative, "/")
	epoch, err := strconv.ParseInt(raw, 10, 64)
	if !found || err != nil || epoch < 1 || raw != strconv.FormatInt(epoch, 10) ||
		(scope.Kind == batch.EraseOwnerCancel && epoch != scope.Owner.Epoch) {
		return false
	}
	digest, err := hex.DecodeString(strings.TrimSuffix(unit, "/"))
	return err == nil && len(digest) == sha256.Size
}

func (s Store) deletePrefixPage(ctx context.Context, a queue.Admitting, loc address) (bool, error) {
	items, err := s.firstVersions(ctx, a, loc)
	if err != nil {
		return false, err
	}
	for _, item := range items {
		if item == nil || item.Generation <= 0 || !strings.HasPrefix(item.Name, loc.name) {
			return false, ErrObjectRef
		}
		if err := a.Err(); err != nil {
			return false, err
		}
		if err := s.deleteGeneration(ctx, address{bucket: loc.bucket, name: item.Name}, item.Generation, false); err != nil {
			return false, err
		}
	}
	return len(items) != 0, nil
}

func (s Store) firstVersions(ctx context.Context, a queue.Admitting, loc address) ([]*gcs.Object, error) {
	token := ""
	// An empty page can have a continuation token. Exhaust the token or
	// return a retryable incomplete result instead of treating it as empty.
	for range 4 {
		if err := a.Err(); err != nil {
			return nil, err
		}
		result, err := s.Objects.List(loc.bucket).Prefix(loc.name).Versions(true).PageToken(token).
			MaxResults(prefixPageSize).Fields("items(name,generation)", "nextPageToken").Context(ctx).Do()
		if err != nil {
			if ctx.Err() != nil {
				return nil, ctx.Err()
			}
			return nil, ErrStorageCall
		}
		if len(result.Items) > prefixPageSize {
			return nil, ErrObjectRef
		}
		if len(result.Items) != 0 || result.NextPageToken == "" {
			return result.Items, nil
		}
		token = result.NextPageToken
	}
	return nil, ErrPrefixIncomplete
}
