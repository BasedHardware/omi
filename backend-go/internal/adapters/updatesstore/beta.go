package updatesstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func captured(tx *docstore.GlobalTx, tag string) (int64, error) {
	ref, err := docstore.Doc("desktop_beta_admission", "control")
	if err != nil {
		return 0, err
	}
	var row map[string]any
	if _, err = tx.Get(ref, &row); err != nil {
		return 0, err
	}
	generation, refused := rules.CaptureAdmission(row, tag)
	if refused != nil {
		return 0, refused
	}
	return generation, nil
}

// CaptureBeta reads the operator fence without holding it across GitHub calls.
func (d *Documents) CaptureBeta(ctx context.Context, call apix.Call, tag string) (int64, error) {
	if err := call.Err(); err != nil {
		return 0, err
	}
	var n int64
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		var err error
		n, err = captured(tx, tag)
		return err
	})
	return n, txErr
}

// CommitBeta rechecks the fence and atomically retains the artifact and moves the pointer.
func (d *Documents) CommitBeta(ctx context.Context, call apix.Call, m rules.Manifest, generation int64, now time.Time) (any, bool, error) {
	if err := call.Err(); err != nil {
		return nil, false, err
	}
	manifest, err := docstore.Doc(manifestsCollection, m.ReleaseID())
	if err != nil {
		return nil, false, err
	}
	pointer, err := docstore.Doc(channelsCollection, "macos-beta")
	if err != nil {
		return nil, false, err
	}
	var next map[string]any
	var retry bool
	txErr := d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		observed, err := captured(tx, m.ReleaseID())
		if err != nil {
			return err
		}
		if observed != generation {
			return &rules.RefusalError{Refusal: rules.RefusalGeneration, Rule: "admission_changed"}
		}
		retained, err := retainedBeta(tx, manifest, m)
		if err != nil {
			return err
		}
		var current map[string]any
		if _, err = tx.Get(pointer, &current); err != nil {
			return err
		}
		var changed bool
		var refused *rules.RefusalError
		next, changed, refused = rules.AdvanceBeta(current, m, now)
		if refused != nil {
			return refused
		}
		if !retained {
			err = tx.Create(manifest, m.Fields())
		}
		if err != nil {
			return err
		}
		retry = retained && !changed
		if changed {
			return tx.Set(pointer, next)
		}
		return nil
	})
	return next["generation"], retry, txErr
}

func retainedBeta(tx *docstore.GlobalTx, ref docstore.Ref, m rules.Manifest) (bool, error) {
	var previous map[string]any
	found, err := tx.Get(ref, &previous)
	if err != nil || !found {
		return false, err
	}
	old, refused := rules.ValidateManifest(previous)
	if refused != nil {
		return false, refused
	}
	if !m.Equal(old) {
		return false, &rules.RefusalError{Refusal: rules.RefusalImmutable, Rule: "beta_manifest_changed"}
	}
	return true, nil
}

// InvalidateBeta refreshes the release projection before expiring the live pointer.
func (p *PointerCache) InvalidateBeta(ctx context.Context, call apix.Call) error {
	for _, path := range []string{"github_releases_desktop", pointerPath(rules.MacOS, rules.Beta)} {
		if err := call.Err(); err != nil {
			return err
		}
		if _, err := p.cache.redis.Del(ctx, p.cache.key(path)); err != nil {
			return err
		}
	}
	return nil
}

// ReserveCandidate advances only the reservation, leaving admission policy unchanged.
func (d *Documents) ReserveCandidate(ctx context.Context, call apix.Call, tag string, now time.Time) (int64, error) {
	if err := call.Err(); err != nil {
		return 0, err
	}
	ref, err := docstore.Doc("desktop_beta_admission", "control")
	if err != nil {
		return 0, err
	}
	var result int64
	err = d.store.Global(ctx, func(tx *docstore.GlobalTx) error {
		row := map[string]any{}
		exists, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		generation, changed, refused := rules.ReserveCandidate(row, exists, tag, now)
		if refused != nil {
			return refused
		}
		result = generation
		if changed {
			return tx.Set(ref, row)
		}
		return nil
	})
	return result, err
}
