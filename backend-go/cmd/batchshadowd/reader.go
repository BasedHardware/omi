package main

import (
	"context"
	"errors"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const readTimeout = 15 * time.Second

// All Firestore reads, including worker reads, cross this budget before they reach Reader.
type meteredReader struct {
	reader *docstore.Reader
	budget *readBudget
}

func openMeteredReader(ctx context.Context, cfg config, budget *readBudget) (meteredReader, error) {
	reader, err := docstore.OpenReader(ctx, docstore.Config{
		Project: cfg.firestoreProject, Database: cfg.firestoreDatabase, Emulator: cfg.emulator,
	}, docstore.WithReadCounter(func(op string) { budget.metrics.firestoreCall("batchshadowd:" + op) }))
	if err != nil {
		return meteredReader{}, errors.New("shadow Firestore reader failed")
	}
	return meteredReader{reader: reader, budget: budget}, nil
}

func (r meteredReader) Lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error) {
	ctx, cancel := context.WithTimeout(ctx, readTimeout)
	defer cancel()
	if _, err := r.budget.reserve(ctx, len(refs)); err != nil {
		return nil, err
	}
	r.budget.metrics.budgetReads.Add(float64(len(refs)))
	return r.reader.Lookup(ctx, refs)
}

func (r meteredReader) ScanChildren(ctx context.Context, parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	ctx, cancel := context.WithTimeout(ctx, readTimeout)
	defer cancel()
	minute, err := r.budget.reserve(ctx, scan.Limit)
	if err != nil {
		return nil, err
	}
	rows, err := r.reader.ScanChildren(ctx, parent, scan)
	charged := scan.Limit
	if err == nil {
		// Firestore bills at least one read for a successful empty query.
		used := max(1, len(rows))
		if r.budget.refund(ctx, minute, scan.Limit-used) != nil {
			slog.Warn("shadow read reservation retained")
		} else {
			charged = used
		}
	}
	r.budget.metrics.budgetReads.Add(float64(charged))
	return rows, err
}

func (r meteredReader) ReadDeletionMarker(ctx context.Context, owner string) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(ctx, readTimeout)
	defer cancel()
	if _, err := r.budget.reserve(ctx, 1); err != nil {
		return nil, err
	}
	r.budget.metrics.budgetReads.Inc()
	return r.reader.ReadDeletionMarker(ctx, owner)
}
