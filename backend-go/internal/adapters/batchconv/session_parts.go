package batchconv

import (
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

const (
	// partsInlineTarget is transcript_multipart.INLINE_TARGET: a larger encoded transcript
	// is stored in parts.
	partsInlineTarget = 768 << 10
	// partsDocumentBudget is the size a document may reach before its transcript moves to
	// parts, and the most a parent with a manifest may hold (conversations_v3's 900 KiB guard).
	partsDocumentBudget = 900 << 10
)

// ErrPartsPreparation marks a local encoding or validation failure before a write.
var ErrPartsPreparation = errors.New("batchconv: could not prepare transcript parts")

// ErrPartsBudget marks a local document or transaction budget check before a write.
var ErrPartsBudget = errors.New("batchconv: transcript parts over local budget")

// ErrPartsUnavailable refuses a write to a conversation whose transcript is in parts when
// this writer may not rewrite them: the switch is off, the row is excluded, or its parts
// cannot be verified. The stored transcript stays readable and the write is retried.
var ErrPartsUnavailable = errors.New("batchconv: multipart transcript write unavailable")

// storedParts is a multipart transcript read in the publishing transaction.
type storedParts struct {
	manifest transcriptparts.Manifest
	marker   map[string]any
}

// readParts returns the stored row with a multipart transcript opened in place, and the
// parts it came from. An inline row is returned as it is.
func (s SessionWriter) readParts(tx *docstore.Tx, owner, cid string, stored map[string]any) (map[string]any, *storedParts, error) {
	raw := stored[transcriptField]
	if !transcriptparts.Is(raw) {
		return stored, nil, nil
	}
	manifest, err := transcriptparts.Parse(cid, raw)
	if err != nil || stored[transcriptparts.TrackedField] != transcriptparts.Tracked(manifest.Parts()) {
		return nil, nil, errors.Join(ErrPartsUnavailable, crypt.ErrUnreadable)
	}
	// One query per 30 documents reads every part and the retirement marker.
	conversation, err := docstore.Doc("users", owner, "conversations", cid)
	if err != nil {
		return nil, nil, err
	}
	keys := append(manifest.Parts(), transcriptparts.MarkerID)
	refs := make([]docstore.Ref, len(keys))
	for i, key := range keys {
		if refs[i], err = partRef(owner, cid, key); err != nil {
			return nil, nil, err
		}
	}
	found, err := tx.ExistingChildren(conversation, transcriptparts.Collection, refs)
	s.count("flush", "read", max(1, len(found)))
	if err != nil {
		return nil, nil, err
	}
	blobs := map[string][]byte{}
	for i, key := range keys[:len(keys)-1] {
		row, exists := found[refs[i]]
		blob, isBytes := row["blob"].([]byte)
		if !exists || !isBytes {
			return nil, nil, errors.Join(ErrPartsUnavailable, crypt.ErrUnreadable)
		}
		blobs[key] = blob
	}
	segments, err := manifest.Load(s.Codec, owner, blobs)
	if err != nil {
		return nil, nil, errors.Join(ErrPartsUnavailable, crypt.ErrUnreadable)
	}
	queued := found[refs[len(refs)-1]]
	logical := maps.Clone(stored)
	logical[transcriptField] = segments
	return logical, &storedParts{manifest: manifest, marker: queued}, nil
}

// partition stores the encoded transcript in parts when the document would otherwise pass
// its budget, or when it is in parts already. Below the budget fields are left exactly as
// the inline encoder made them. stage writes the new parts and the retirement marker after
// the parent update, in the same transaction.
func (s SessionWriter) partition(owner, cid string, stored map[string]any, prior *storedParts, fields map[string]any) (func(*docstore.Tx) error, error) {
	none := func(*docstore.Tx) error { return nil }
	inline, encoded := fields[transcriptField]
	if !encoded || !oversized(owner, cid, stored, fields) && prior == nil {
		return none, nil
	}
	segments, err := reveal(s.Codec, owner, inline, true)
	list, isList := segments.([]any)
	// Only promoting an inline transcript needs the switch. A conversation already in parts
	// keeps taking words when it goes off: an inline rewrite would not fit its document.
	// Only an enhanced row is promoted: readers of standard rows open the inline field directly.
	admitted := prior != nil || s.PartsEnabled != nil && s.PartsEnabled(owner) &&
		effectiveField(fields, stored, "data_protection_level") == "enhanced"
	if prior == nil && awaitsAudioCleanup(stored) {
		admitted = false
	}
	if !admitted || err != nil || !isList || !partsEligible(stored, fields, list) {
		if prior == nil {
			return none, nil // As before: Firestore refuses the oversized write and it is retried.
		}
		return nil, ErrPartsUnavailable
	}
	var previous *transcriptparts.Manifest
	var before []string
	if prior != nil {
		previous, before = &prior.manifest, prior.manifest.Parts()
	}
	write, err := transcriptparts.Prepare(s.Codec, owner, cid, list, previous, s.Clock.Now())
	switch {
	case errors.Is(err, transcriptparts.ErrFits):
		// One part is left: it is stored inline again and every previous part retires.
		write = &transcriptparts.Write{Blobs: map[string][]byte{}}
	case err != nil:
		return nil, errors.Join(ErrPartsPreparation, err, &docstore.DocumentSizeError{})
	default:
		fields[transcriptField] = write.Manifest
	}
	fields[transcriptparts.PresentField] = true
	fields[transcriptparts.TrackedField] = transcriptparts.Tracked(write.Live)
	written := 0
	for _, blob := range write.Blobs {
		written += len(blob)
	}
	if oversized(owner, cid, stored, fields) || written > transcriptparts.MaxWriteBytes {
		return nil, errors.Join(ErrPartsBudget, &docstore.DocumentSizeError{})
	}
	var marker map[string]any
	if retiring := transcriptparts.Retiring(before, write.Live); len(retiring) != 0 {
		if marker, err = transcriptparts.PlanMarker(prior.marker, retiring, docstore.ServerTimestamp); err != nil {
			return nil, errors.Join(ErrPartsUnavailable, err)
		}
	}
	return func(tx *docstore.Tx) error { return s.stageParts(tx, owner, cid, write.Blobs, marker) }, nil
}

// stageParts writes new parts and then the retirement marker.
func (s SessionWriter) stageParts(tx *docstore.Tx, owner, cid string, blobs map[string][]byte, marker map[string]any) error {
	for _, key := range slices.Sorted(maps.Keys(blobs)) {
		part, err := partRef(owner, cid, key)
		if err != nil {
			return err
		}
		// A digest names immutable bytes, so writing a stored part again changes nothing.
		if err := tx.Set(part, map[string]any{"blob": blobs[key]}); err != nil {
			return err
		}
		s.count("flush", "write", 1)
	}
	if marker == nil {
		return nil
	}
	markerRef, err := partRef(owner, cid, transcriptparts.MarkerID)
	if err != nil {
		return err
	}
	s.count("flush", "write", 1)
	return tx.Set(markerRef, marker)
}

// oversized reports whether the stored document with these fields passes its budget.
func oversized(owner, cid string, stored, fields map[string]any) bool {
	if raw, ok := fields[transcriptField]; ok && !transcriptparts.Is(raw) {
		switch inline := raw.(type) {
		case []byte:
			if len(inline) > partsInlineTarget {
				return true
			}
		case string:
			if len(inline) > partsInlineTarget {
				return true
			}
		}
	}
	merged := maps.Clone(stored)
	maps.Copy(merged, fields)
	return transcriptparts.DocumentBytes("users/"+owner+"/conversations/"+cid, merged) > partsDocumentBudget
}

// awaitsAudioCleanup keeps a row whose audio is being removed, or is gone, from starting parts.
// A row that already has parts keeps its writer until it is deleted, as an inline row does.
func awaitsAudioCleanup(stored map[string]any) bool {
	return truthy(stored["v3_audio_purge_pending"]) || truthy(stored["v3_audio_erased"])
}

// partsEligible follows Python's exclusions: a locked row, backfill lineage and revocable
// recurring-voice links stay inline (conversation_headroom.make_space, multipart_backfill_bound).
func partsEligible(stored, fields map[string]any, segments []any) bool {
	if truthy(effectiveField(fields, stored, "is_locked")) || truthy(effectiveField(fields, stored, "deleted")) {
		return false
	}
	for _, key := range []string{"backfilled", "v3_backfill_run", "_v3_backfill_run", "v3_backfill_prior"} {
		if truthy(effectiveField(fields, stored, key)) {
			return false
		}
	}
	return !slices.ContainsFunc(segments, func(item any) bool {
		_, linked := asMap(item)["recurring_voice_id"]
		return linked
	})
}

func partRef(owner, cid, key string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "conversations", cid, transcriptparts.Collection, key)
}
