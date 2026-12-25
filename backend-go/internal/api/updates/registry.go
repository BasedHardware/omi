package updates

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Registry reads retained immutable release manifests.
type Registry interface {
	Release(context.Context, apix.Call, string) (rules.Manifest, bool, error)
}

func decodeReleaseID(in apix.Input) (string, *apix.Error) { return in.Path("release_id"), nil }

type object = map[string]any

func encodeObject(body object) apix.Output { return apix.Output{Body: body} }

func conflict(detail string) *apix.Error {
	return &apix.Error{Status: 409, Reason: ReasonRegistryConflict, Detail: detail}
}

func registryError(err error) error {
	if refused, ok := errors.AsType[*rules.RefusalError](err); ok {
		return conflict(refused.Refusal.Detail())
	}
	return &apix.Error{Status: 503, Reason: ReasonStoreUnavailable, Detail: "Release registry is temporarily unavailable"}
}

func digest(m rules.Manifest) string {
	sum := sha256.Sum256([]byte(m.Canonical(true)))
	return hex.EncodeToString(sum[:])
}

func (u unit) release(ctx context.Context, call apix.Call, id string) (object, error) {
	manifest, found, err := u.ports.Registry.Release(ctx, call, strings.TrimSpace(id))
	if err != nil {
		return nil, registryError(err)
	}
	if !found {
		return nil, notFound(ReasonManifestNotFound, "desktop release manifest not found")
	}
	return object{"success": true, "manifest": manifest.Fields(), "manifest_sha256": digest(manifest)}, nil
}
