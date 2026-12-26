package main

import (
	"cmp"
	"context"
	"os"
	"strings"

	firestoreadmin "google.golang.org/api/firestore/v1"
	"google.golang.org/api/storage/v1"

	ops "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func retention(ctx context.Context, db *docstore.Store, project, emulator string) (ops.Retention, error) {
	if emulator != "" {
		return ops.Retention{}, nil
	}
	objects, err := storage.NewService(ctx)
	if err != nil {
		return ops.Retention{}, err
	}
	backups, err := firestoreadmin.NewService(ctx)
	if err != nil {
		return ops.Retention{}, err
	}
	env := func(key string) string { return strings.TrimSpace(os.Getenv(key)) }
	return ops.Retention{DB: db, Objects: objects, Backups: backups, Database: "projects/" + project + "/databases/" + cmp.Or(env("FIRESTORE_DATABASE"), "(default)"), Archive: cmp.Or(env("BUCKET_PRIVATE_CLOUD_SYNC"), "omi-private-cloud-sync"), Recordings: cmp.Or(env("BUCKET_MEMORIES_RECORDINGS"), "memories-recordings"), Regional: env("BUCKET_AUDIO_CANONICAL_REGIONAL"), Derived: env("BUCKET_AUDIO_DERIVED")}, nil
}
