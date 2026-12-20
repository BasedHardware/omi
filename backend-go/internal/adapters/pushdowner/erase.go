package pushdowner

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func eraseRef(uid string, e pushd.CustodyErase) (docstore.Ref, error) {
	key := sha256.Sum256([]byte(e.Bucket + "\x00" + e.Path + "\x00" + strconv.FormatInt(e.Generation, 10)))
	return docstore.Doc("users", uid, "pending_custody_erases", hex.EncodeToString(key[:]))
}

// StageErase persists intent before the external call. Replay must match an
// existing row and cannot create one. A hold or publication leaves it pending.
func (s Store) StageErase(ctx context.Context, uid string, e pushd.CustodyErase, replay bool) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	var allowed bool
	err = s.Docs.Fenced(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var prior pushd.CustodyErase
		exists, readErr := tx.Get(ref, &prior)
		if readErr != nil {
			return readErr
		}
		if exists && prior != e || replay && !exists {
			return ErrAuthority
		}
		var checkErr error
		allowed, checkErr = s.eraseAllowed(tx, uid, e)
		if checkErr != nil {
			return checkErr
		}
		if exists {
			return nil
		}
		return tx.Create(ref, e)
	})
	if err != nil {
		return err
	}
	if !allowed {
		return ErrAuthority
	}
	return nil
}

func (s Store) eraseAllowed(tx *docstore.Tx, uid string, e pushd.CustodyErase) (bool, error) {
	err := s.checkWrite(tx, uid, e.ConversationID)
	if !errors.Is(err, ErrConversationDeleted) && !errors.Is(err, ErrDestructiveOperation) {
		return false, err
	}
	hold, err := docstore.Doc("legal_holds", uid)
	if err != nil {
		return false, err
	}
	var state docstore.DeletionState
	if _, err = tx.Get(hold, &state.Hold); err != nil {
		return false, err
	}
	if !state.HoldClear() {
		return false, nil
	}
	key := sha256.Sum256([]byte(strings.TrimSuffix(e.MediaPath, ".enc")))
	ref, err := docstore.Doc("users", uid, "raw_live_routes", hex.EncodeToString(key[:]))
	if err != nil {
		return false, err
	}
	var route map[string]any
	exists, err := tx.Get(ref, &route)
	if err != nil {
		return false, err
	}
	return !exists || (route["receipt"] == nil && route["published_for"] == nil && route["path"] == e.MediaPath && route["bucket"] == e.Bucket && route["conversation_id"] == e.ConversationID), nil
}

// ResolveErase retires only the exact row whose generation is known absent.
func (s Store) ResolveErase(ctx context.Context, uid string, e pushd.CustodyErase) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var prior pushd.CustodyErase
		exists, err := tx.Get(ref, &prior)
		if err != nil || !exists {
			return err
		}
		if prior != e {
			return ErrAuthority
		}
		return tx.Delete(ref)
	})
}

// CheckReusable blocks a duplicate upload from acknowledging an object still
// awaiting erasure, even if the original deletion gate has since expired.
func (s Store) CheckReusable(ctx context.Context, uid string, e pushd.CustodyErase) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	return s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var pending pushd.CustodyErase
		exists, readErr := tx.Get(ref, &pending)
		if readErr != nil {
			return readErr
		}
		if exists {
			return ErrAuthority
		}
		return nil
	})
}
