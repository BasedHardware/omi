package docstoretest

import (
	"os"
	"testing"

	"cloud.google.com/go/firestore"
	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// FlagReader returns a separate endpoint for one principal with only the
// apidFlagsRead grant. The emulator itself does not enforce IAM. Authorize the
// actual RPCs before forwarding, including the database in the request body.
func (b Bench) FlagReader(tb testing.TB, get, list bool) docstore.Config {
	tb.Helper()
	cfg := b.config
	cfg.Database = "omi-flags"
	db := "projects/" + cfg.Project + "/databases/" + cfg.Database
	cfg.Emulator = proxyEndpoint(tb, cfg.Emulator, func(method string, request []byte) error {
		switch method {
		case "/google.firestore.v1.Firestore/BatchGetDocuments":
			var req pb.BatchGetDocumentsRequest
			if get && proto.Unmarshal(request, &req) == nil && req.GetDatabase() == db {
				return nil
			}
		case "/google.firestore.v1.Firestore/RunQuery":
			var req pb.RunQueryRequest
			if get && list && proto.Unmarshal(request, &req) == nil && req.GetParent() == db+"/documents" {
				return nil
			}
		}
		return status.Error(codes.PermissionDenied, "outside the flag reader grant")
	})
	return cfg
}

// DevFlagReader uses the ambient fixture identity for both the Go reader and
// the negative create probe. Never accept a caller-supplied project or database.
func DevFlagReader(tb testing.TB) (docstore.Config, *firestore.Client) {
	tb.Helper()
	if os.Getenv("TEST_WORKERD_FLAGS_IAM") != "1" {
		tb.Skip("requires the isolated dev IAM fixture described in deploy/workerd")
	}
	if os.Getenv(HostEnv) != "" {
		tb.Fatal("cloud IAM verification cannot use the emulator")
	}
	cfg := docstore.Config{Project: "based-hardware-dev", Database: "workerd-iam-flags"}
	client, err := firestore.NewClientWithDatabase(tb.Context(), cfg.Project, cfg.Database)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := client.Close(); err != nil {
			tb.Error(err)
		}
	})
	return cfg, client
}
