package updatesstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Publisher binds rollback's precommit marker to the same cache as publication.
type Publisher struct {
	*PointerCache
	store *docstore.Store
}

// NewPublisher binds the global transaction store and its incident cache.
func NewPublisher(store *docstore.Store, cache *PointerCache) *Publisher {
	return &Publisher{cache, store}
}

type incidentRefs struct{ control, pointer, audit, manifest docstore.Ref }

func shaText(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

func refsFor(fields map[string]any) (incidentRefs, error) {
	var refs incidentRefs
	id, valid := fields["request_id"].(string)
	tag, ok := fields["target_release_id"].(string)
	if !valid || !ok {
		return refs, docstore.ErrPath
	}
	var err error
	if refs.control, err = docstore.Doc("desktop_beta_admission", "control"); err != nil {
		return refs, err
	}
	if refs.pointer, err = docstore.Doc(channelsCollection, "macos-beta"); err != nil {
		return refs, err
	}
	if refs.audit, err = docstore.Doc("desktop_beta_breakglass_audits", shaText(id)); err != nil {
		return refs, err
	}
	refs.manifest, err = docstore.Doc(manifestsCollection, tag)
	return refs, err
}

func (r incidentRefs) load(tx *docstore.GlobalTx, i *rules.Incident) error {
	for _, row := range []struct {
		ref docstore.Ref
		dst *map[string]any
	}{
		{r.control, &i.Control}, {r.pointer, &i.Current}, {r.audit, &i.Audit}, {r.manifest, &i.Stored},
	} {
		if _, err := tx.Get(row.ref, row.dst); err != nil {
			return err
		}
	}
	return nil
}

func (r incidentRefs) commit(tx *docstore.GlobalTx, i rules.Incident, pointer map[string]any) error {
	if err := tx.Create(r.audit, i.Audit); err != nil {
		return err
	}
	if i.Request["operation"] == "rollout" && i.Stored == nil {
		if err := tx.Create(r.manifest, i.Emergency.Fields()); err != nil {
			return err
		}
	}
	if err := tx.Set(r.control, i.Control); err != nil {
		return err
	}
	return tx.Set(r.pointer, pointer)
}

// Incident checks the immutable audit before replay and fences a rollback before writing.
func (d *Publisher) Incident(ctx context.Context, call apix.Call, request map[string]any, emergency rules.Manifest, now time.Time) (any, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	refs, err := refsFor(request)
	if err != nil {
		return nil, err
	}
	var pointer map[string]any
	var target rules.Manifest
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		i := rules.Incident{Request: request, Emergency: emergency}
		if loadErr := refs.load(tx, &i); loadErr != nil {
			return loadErr
		}
		var retry bool
		var refused *rules.RefusalError
		target, retry, refused = i.Resolve()
		if refused != nil {
			return refused
		}
		digest := "sha256:" + shaText(target.Canonical(false))
		if retry {
			if i.Audit["target_manifest_sha256"] != digest {
				return &rules.RefusalError{Refusal: rules.RefusalState, Rule: "used_request"}
			}
			pointer = i.Current
			return nil
		}
		i.Audit = map[string]any{}
		pointer, refused = i.Pause(target, digest, now)
		if refused != nil {
			return refused
		}
		if request["operation"] == "rollback" && !d.rollback(ctx, pointer, nil) {
			return updates.ErrBetaFence
		}
		return refs.commit(tx, i, pointer)
	})
	if txErr != nil {
		return nil, txErr
	}
	if err = call.Err(); err != nil {
		return nil, err
	}
	return pointer["generation"], d.publishIncident(ctx, request, pointer, target)
}

func (d *Publisher) publishIncident(ctx context.Context, request, pointer map[string]any, target rules.Manifest) error {
	if request["operation"] == "rollback" {
		if !d.rollback(ctx, pointer, target.Fields()) {
			return updates.ErrBetaPublish
		}
		return nil
	}
	_, err := d.cache.redis.Del(ctx, d.cache.key(pointerPath(rules.MacOS, rules.Beta)))
	return err
}

func (p *PointerCache) rollback(ctx context.Context, pointer, manifest map[string]any) bool {
	generation, ok := pointerGeneration(pointer)
	if !ok {
		return false
	}
	data := map[string]any{"cached_at": rules.PyISOFormat(p.clock.Now())}
	ttl := rules.PointerLastGoodTTL
	if manifest == nil {
		data["pending"] = true
		data["pointer"] = map[string]any{"generation": generation}
		ttl = rules.PointerLiveTTL
	} else {
		if t, ok := pointer["updated_at"].(time.Time); ok {
			pointer["updated_at"] = strings.Replace(rules.PyISOFormat(t), "T", " ", 1)
		}
		data["pointer"] = pointer
		data["manifest"] = manifest
	}
	raw, err := json.Marshal(data)
	if err != nil {
		return false
	}
	path := pointerPath(rules.MacOS, rules.Beta)
	_, err = p.cache.redis.Do(ctx, "EVAL", rememberPointer, "2", p.cache.key(path), p.cache.key(path+":lkg"), string(raw), redisx.Itoa(generation), redisx.Itoa(int64(rules.PointerLiveTTL/time.Second)), redisx.Itoa(int64(ttl/time.Second)))
	return err == nil
}
