// Command supportd serves the private Cloud Run IAM support API.
package main

import (
	"context"
	"crypto/rand"
	"errors"
	"log/slog"
	"net"
	"os"
	"os/signal"
	"strings"
	"syscall"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"

	ops "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx)
	stop()
	if err != nil {
		slog.Error("support service stopped", "error", err)
		os.Exit(1)
	}
}

func run(ctx context.Context) error {
	project := os.Getenv("FIRESTORE_PROJECT")
	emulator := os.Getenv("FIRESTORE_EMULATOR_HOST")
	endpoint := ""
	if emulator != "" {
		host := os.Getenv("FIREBASE_AUTH_EMULATOR_HOST")
		if !strings.HasPrefix(project, "demo-") || !loopback(emulator) || !loopback(host) {
			return errors.New("support emulation requires loopback stores and a demo project")
		}
		endpoint = "http://" + host
	}
	if project == "" {
		return errors.New("support requires FIRESTORE_PROJECT")
	}
	db, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: emulator, Database: os.Getenv("FIRESTORE_DATABASE")})
	if err != nil {
		return err
	}
	defer func() {
		if closeErr := db.Close(); closeErr != nil {
			slog.Error("support store close failed")
		}
	}()
	d, err := supportadminstore.NewEmailDirectory(ctx, project, endpoint)
	if err != nil {
		return err
	}
	raw, ok := os.LookupEnv("SUPPORT_API_ALLOWED_CALLERS")
	if !ok {
		raw = "support-operator@based-hardware.iam.gserviceaccount.com"
	}
	caller := ops.SupportCaller{Audience: os.Getenv("SUPPORT_API_AUDIENCE"), Validate: idtoken.Validate}
	for email := range strings.SplitSeq(raw, ",") {
		if strings.TrimSpace(email) != "" {
			caller.Callers = append(caller.Callers, strings.TrimSpace(email))
		}
	}
	metadata, err := retention(ctx, db, project, emulator)
	if err != nil {
		return err
	}
	server, err := supportServer(db, d, caller, clock.System{}, metadata)
	if err != nil {
		return err
	}
	return server.Serve(ctx)
}

func loopback(addr string) bool {
	host, port, err := net.SplitHostPort(addr)
	return err == nil && port != "" && net.ParseIP(host).IsLoopback()
}

func supportServer(db *docstore.Store, d supportadminstore.EmailDirectory, caller ops.SupportCaller, c clock.Clock, metadata ops.Retention) (*apix.Server, error) {
	auth := make(apix.Authenticators)
	auth[apix.AuthSupportCaller] = caller
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	cfg := apix.Config{Addr: ":" + port, OpsAddr: "127.0.0.1:9090", MaxSeries: 30000, Timeouts: apix.DefaultTimeouts(), LogSalt: []byte(rand.Text())}
	server, err := apix.New(cfg, auth, unsupported{}, unsupported{}, prometheus.NewRegistry(), c, slog.Default())
	if err != nil {
		return nil, err
	}
	store := ops.Store{DB: db}
	unit, err := adminopstail.SupportUnit(adminopstail.Ports{
		Retention: metadata.Check, Config: adminopstail.Config{LaunchDate: os.Getenv("SUBSCRIPTION_LAUNCH_DATE"), Stage: strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))), CreditEnabled: creditEnabled(), ReleaseSHA: os.Getenv("OMI_BACKEND_RELEASE_SHA")}, Clock: c, Store: store, Customer: store, Balance: store,
		Inspections: supportadminstore.Inspections{Ports: supportadminstore.SupportPorts(db, d, c)},
		Audit:       ops.Audit{DB: db, Clock: c},
	})
	if err != nil {
		return nil, err
	}
	return server, server.Mount(unit)
}

// Service identities have no tenant. Every target read and write is fenced by the adapter.
type unsupported struct{}

func (unsupported) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{}, errors.New("unexpected tenant gate")
}
func (unsupported) Take(context.Context, apix.RateLimit, string) (apix.Count, error) {
	return apix.Count{}, errors.New("unexpected support rate limit")
}

func creditEnabled() bool {
	switch strings.ToLower(strings.TrimSpace(os.Getenv("SUPPORT_TRANSCRIPTION_CREDIT_ENABLED"))) {
	case "0", "off", "no", "false":
		return false
	}
	return true
}
