// Command gatewayd is the Go draft of the LLM gateway (backend/llm_gateway): the service
// that authenticates internal callers, calls model providers, keeps keyed chat operations
// idempotent and records every provider attempt in the ledger.
//
// It is not deployed. See docs/ports/gateway/WIRING.md.
package main

import (
	"context"
	"crypto/rand"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewaypolicybridge"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewaystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const startupTimeout = 30 * time.Second

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], os.LookupEnv, os.Stdout, logger)
	cancel()
	if err != nil {
		logger.Error("gatewayd stopped", "reason", err.Error())
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, lookup lookupEnv, stdout io.Writer, logger *slog.Logger) error {
	flags := flag.NewFlagSet("gatewayd", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	printEnv := flags.Bool("print-env", false, "print every configuration key the binary reads, then exit")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return errors.New("usage: gatewayd [-print-env]")
	}
	if *printEnv {
		for _, key := range envKeys() {
			if _, err := fmt.Fprintln(stdout, key); err != nil {
				return err
			}
		}
		return nil
	}
	cfg, err := readConfig(lookup)
	if err != nil {
		return err
	}
	return serve(ctx, cfg, logger)
}

func serve(ctx context.Context, cfg config, logger *slog.Logger) (err error) {
	startup, endStartup := context.WithTimeout(ctx, startupTimeout)
	defer endStartup()
	docs, err := docstore.Open(startup, cfg.firestore)
	if err != nil {
		return errors.New("could not open Firestore")
	}
	defer func() { err = errors.Join(err, docs.Close()) }()
	registry := prometheus.NewRegistry()
	unit, err := mountGateway(cfg, docs, providerClient(), clock.System{}, registry)
	if err != nil {
		return err
	}
	authenticators := make(apix.Authenticators)
	server, err := apix.New(cfg.shell, authenticators, unused{}, unused{}, registry, clock.System{}, logger)
	if err != nil {
		return err
	}
	if mountErr := server.Mount(unit); mountErr != nil {
		return mountErr
	}
	return server.Serve(ctx)
}

// mountGateway builds the gateway unit from its adapters.
func mountGateway(cfg config, docs *docstore.Store, client *http.Client, clk clock.Clock, registry prometheus.Registerer) (apix.Unit, error) {
	store, err := gatewaystore.New(docs, cfg.store, clk, rand.Reader)
	if err != nil {
		return apix.Unit{}, errors.New("the idempotency encryption secret must be at least 32 bytes")
	}
	observer, err := newObserver(registry)
	if err != nil {
		return apix.Unit{}, err
	}
	cfg.providers.OnCloseError = observer.closeErrors.Inc
	providers, err := gatewayproviders.New(cfg.providers, client)
	if err != nil {
		return apix.Unit{}, err
	}
	resolver, err := gatewaypolicybridge.Load(func(key string) (string, bool) {
		if cfg.policyLookup == nil {
			return "", false
		}
		return cfg.policyLookup(key)
	}, clk, cfg.providers.Endpoints["openai"].APIKey != "")
	if err != nil {
		return apix.Unit{}, err
	}
	return gateway.New(cfg.unit, gateway.Ports{
		Resolver:  resolver,
		Providers: providers, Operations: store, Ledger: store, Entropy: entropy{}, Observer: observer, Clock: clk,
	}), nil
}

// providerClient dials public addresses only: a provider URL that resolves to a private or
// metadata address is refused at connect time.
func providerClient() *http.Client {
	dialer := &net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}
	return &http.Client{Transport: &http.Transport{
		DialContext:         safehttp.PublicDial(net.DefaultResolver, dialer),
		ForceAttemptHTTP2:   true,
		MaxIdleConnsPerHost: 64,
		IdleConnTimeout:     90 * time.Second,
		TLSHandshakeTimeout: 10 * time.Second,
	}}
}

// unused is the shell's deletion gate and rate limiter for a binary whose routes declare
// neither. If the shell ever asks, the answer is an error, which the shell treats as a
// refusal.
type unused struct{}

var errUnused = errors.New("gatewayd: no route uses the deletion gate or a rate limit")

func (unused) Status(context.Context, string) (apix.Marker, error) { return apix.Marker{}, errUnused }

func (unused) Take(context.Context, apix.RateLimit, string) (apix.Count, error) {
	return apix.Count{}, errUnused
}
