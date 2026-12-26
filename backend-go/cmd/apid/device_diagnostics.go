package main

import (
	"cmp"
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"os"
	"slices"

	"google.golang.org/api/firestore/v1"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type diagnosticClients struct {
	tickets *supportadminstore.DiagnosticsStore
	upload  func(context.Context, apix.Call, []byte) (string, error)
	schema  *firestore.ProjectsDatabasesCollectionGroupsFieldsService
}

func (b *batch) chunkDiagnostics() (apix.Unit, error) {
	if b.docs == nil {
		return adminopstail.ChunkDiagnostics(adminopstail.Ports{}), nil
	}
	if b.flags == nil || b.diagnostics.schema == nil {
		return apix.Unit{}, errors.New("missing chunk diagnostics controls")
	}
	controls := adminopstailstore.ChunkControls{Snapshot: b.flags.Snapshot, Fields: b.diagnostics.schema,
		Database: "projects/" + b.primary.Project + "/databases/" + cmp.Or(b.primary.Database, "(default)")}
	return adminopstail.ChunkDiagnostics(adminopstail.Ports{Store: adminopstailstore.Store{DB: b.docs}, Diagnostics: controls, Clock: clock.System{},
		Config: adminopstail.Config{ChunkEnabled: os.Getenv("MOBILE_CHUNK_DIAGNOSTICS_ENABLED") == "true"}}), nil
}

func (b *batch) deviceTicket() (apix.Unit, error) {
	if b.docs == nil {
		return supportadmin.DeviceTicket(nil), nil
	}
	if b.diagnostics.tickets == nil {
		return apix.Unit{}, errors.New("missing diagnostics reader")
	}
	return supportadmin.DeviceTicket(b.diagnostics.tickets.ReadTicket), nil
}

func (b *batch) deviceDiagnostics() (apix.Unit, error) {
	if b.docs == nil {
		return adminopstail.DeviceDiagnostics(nil), nil
	}
	if b.diagnostics.upload == nil {
		return apix.Unit{}, errors.New("missing device diagnostics storage")
	}
	return adminopstail.DeviceDiagnostics(b.diagnostics.upload), nil
}

func privateBucket() string {
	return cmp.Or(os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"), "omi-private-cloud-sync")
}

func (b *batch) privateStorage(ctx context.Context, scope string) (*gcs.ObjectsService, error) {
	opts := []option.ClientOption{option.WithScopes(scope)}
	if b.primary.Emulator != "" {
		opts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/storage/v1/")}
	}
	service, err := gcs.NewService(ctx, opts...)
	if err != nil {
		return nil, errors.New("cannot open private storage")
	}
	return service.Objects, nil
}

func (b *batch) openPrivateUnits(ctx context.Context, names []string) (bool, error) {
	if err := b.openPlaybackUnits(ctx, names); err != nil {
		return false, err
	}
	if slices.Contains(names, "device-diagnostics") {
		objects, err := b.privateStorage(ctx, gcs.DevstorageReadWriteScope)
		if err != nil {
			return false, err
		}
		s := adminopstailstore.DeviceStorage{Docs: b.docs, Objects: objects, Bucket: privateBucket(), Clock: clock.System{}, Ticket: func() string {
			var buf [6]byte
			rand.Read(buf[:])
			return fmt.Sprintf("%X", buf)
		}}
		b.diagnostics.upload = s.Upload
	}
	if slices.Contains(names, "device-diagnostics-read") {
		objects, err := b.privateStorage(ctx, gcs.DevstorageReadOnlyScope)
		if err != nil {
			return false, err
		}
		b.diagnostics.tickets, err = supportadminstore.NewDiagnostics(supportadminstore.TicketObjects{Bucket: privateBucket(), Objects: objects})
		if err != nil {
			return false, err
		}
	}
	if !slices.Contains(names, "chunk-diagnostics") {
		return b.openReceiptUnits(ctx, names)
	}
	if os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT") == "" {
		return false, errors.New("OMI_FLAGS_FIRESTORE_PROJECT required for chunk diagnostics")
	}
	var opts []option.ClientOption
	if b.primary.Emulator != "" {
		opts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/")}
	}
	schema, err := firestore.NewService(ctx, opts...)
	if err != nil {
		return false, errors.New("cannot open Firestore field controls")
	}
	b.diagnostics.schema = schema.Projects.Databases.CollectionGroups.Fields
	_, err = b.openReceiptUnits(ctx, names)
	return true, err
}
