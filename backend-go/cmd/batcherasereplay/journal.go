package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
)

const journalMaxBytes = 16 << 20
const backupRetention = 7 * 24 * time.Hour

var errJournal = errors.New("batch restore: invalid or incomplete erasure journal export")

type export struct {
	Version     int       `json:"version"`
	RestoredAt  time.Time `json:"restored_at"`
	CoveredFrom time.Time `json:"covered_from"`
	CoveredTo   time.Time `json:"covered_to"`
	Entries     []intent  `json:"entries"`
}

type intent struct {
	AuthorizedAt time.Time `json:"authorized_at"`
	Tenant       string    `json:"tenant"`
	Epoch        int64     `json:"engine_epoch"`
	Kind         string    `json:"scope"`
	Conversation string    `json:"conversation_id,omitempty"`
	Upload       string    `json:"job_id,omitempty"`
	Generation   *int64    `json:"generation"`
}

func (i intent) scope() batch.EraseScope {
	return batch.EraseScope{
		Owner: batch.Owner{ID: i.Tenant, Epoch: i.Epoch}, Kind: i.Kind,
		ConversationID: i.Conversation, UploadID: i.Upload, PrivacyGeneration: *i.Generation,
	}
}

func decodeJournal(r io.Reader) (export, error) {
	limited := &io.LimitedReader{R: r, N: journalMaxBytes + 1}
	decoder := json.NewDecoder(limited)
	decoder.DisallowUnknownFields()
	var data export
	if err := decoder.Decode(&data); err != nil {
		return export{}, errJournal
	}
	if err := decoder.Decode(new(any)); !errors.Is(err, io.EOF) || limited.N <= 0 {
		return export{}, errJournal
	}
	return data, data.validate()
}

func (e export) validate() error {
	if e.Version != 1 || e.CoveredFrom.IsZero() || e.RestoredAt.Before(e.CoveredFrom) ||
		e.CoveredTo.Before(e.RestoredAt) || e.CoveredTo.Sub(e.RestoredAt) > backupRetention || e.Entries == nil {
		return errJournal
	}
	previous := e.CoveredFrom
	for _, i := range e.Entries {
		if i.AuthorizedAt.Before(previous) || i.AuthorizedAt.After(e.CoveredTo) ||
			i.Generation == nil || batch.ValidateEraseScope(i.scope()) != nil {
			return errJournal
		}
		previous = i.AuthorizedAt
	}
	return nil
}

// Replay the overlapping entries too. An intent may have preceded the snapshot
// while object removal or its final row cleanup was still pending.
func replay(ctx context.Context, journal export, eraser batch.Eraser) error {
	if err := journal.validate(); err != nil {
		return err
	}
	for _, entry := range journal.Entries {
		for {
			err := eraser.ReplayErase(ctx, entry.scope())
			if !errors.Is(err, errMoreObjectVersions) {
				if err != nil {
					return err
				}
				break
			}
			if ctx.Err() != nil {
				return ctx.Err()
			}
		}
	}
	return nil
}
