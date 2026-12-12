// Command apid serves the ported HTTP API units: the binary for the "api" runtime profile.
//
// It owns no route. Each unit contributes one file, mount_<unit>.go, and apid mounts the
// generated list of them (units_gen.go, written by tools/mountgen) on the one shell,
// internal/platform/apix. The server's health, readiness and metrics are the shell's; apid
// adds no admin, debug or erase endpoint of its own.
//
//	apid               serve
//	apid -print-env    print every configuration key each unit reads, then exit
//	apid -print-routes print every mounted route with its policy, then exit
//
// The two print modes open nothing and need no environment.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"slices"
	"sort"
	"strings"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const startupTimeout = 30 * time.Second

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], os.LookupEnv, os.Stdout, logger)
	cancel()
	if err != nil {
		logger.Error("apid stopped", "reason", err.Error())
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, lookup lookupEnv, stdout io.Writer, logger *slog.Logger) error {
	flags := flag.NewFlagSet("apid", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	printEnv := flags.Bool("print-env", false, "print every configuration key each unit reads, then exit")
	printRoutes := flags.Bool("print-routes", false, "print every mounted route with its policy, then exit")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return errors.New("usage: apid [-print-env] [-print-routes]")
	}
	b := newBuilder(lookup, logger)
	if *printEnv || *printRoutes {
		return printOnly(b, mounts(), stdout, *printEnv, *printRoutes)
	}
	cfg, err := readConfig(b.Env)
	if err != nil {
		return err
	}
	list := servingMounts(cfg)
	if webhook, _ := b.Env("APID_TWILIO_WEBHOOK_URL"); webhook == "" {
		list = slices.DeleteFunc(list, func(m mount) bool { return m.name == "phonecalls" })
	}
	return serve(ctx, cfg, b, list)
}

// Wave 4 staging routes accept requests only against local demo data. Support
// Admin and payments remain isolated in parityd even with demo data.
func servingMounts(cfg config) []mount {
	return slices.DeleteFunc(mounts(), func(m mount) bool {
		if m.name == "supportadmin" || m.name == "payments" {
			return true
		}
		switch m.name {
		case "developer", "integrations", "taskintegrations", "insights", "chatsessions", "screenframes":
			return !localStaging(cfg)
		default:
			return false
		}
	})
}

func localStaging(cfg config) bool {
	return cfg.firestore.Emulator != "" && strings.HasPrefix(cfg.firestore.Project, "demo-")
}

// printOnly mounts every unit with nothing opened and prints what was asked. A unit that
// cannot mount is reported after the output, because its keys or routes may be incomplete.
func printOnly(b *builder, list []mount, stdout io.Writer, env, routes bool) error {
	readRaw(b.Env)
	units, mountErr := b.mountAll(list)
	var lines []string
	if env {
		lines = append(lines, b.envLines()...)
	}
	if routes {
		lines = append(lines, routeLines(units)...)
	}
	for _, line := range lines {
		if _, err := fmt.Fprintln(stdout, line); err != nil {
			return err
		}
	}
	if mountErr != nil {
		return fmt.Errorf("a unit did not mount, so the list above may be incomplete: %w", mountErr)
	}
	return nil
}

// routeLines lists every route as tab-separated fields, sorted by pattern and method.
func routeLines(units []mounted) []string {
	var lines []string
	for _, m := range units {
		for _, route := range m.unit.Routes {
			p := route.Policy
			auth := make([]string, 0, len(p.Auth))
			for _, class := range p.Auth {
				auth = append(auth, string(class))
			}
			line := fmt.Sprintf("%s\t%s\t%s\tauth=%s\tgate=%s\tlimit=%s\ttimeout=%s\tbody=%d\tsurface=%s\tdomain=%s",
				route.Pattern, route.Method, m.unit.Name, strings.Join(auth, ","), p.Deletion, p.RateLimit.Name,
				p.Timeout, p.MaxBodyBytes, p.Surface, p.DataDomain)
			if p.Deprecated {
				line += "\tdeprecated"
			}
			lines = append(lines, line)
		}
	}
	sort.Strings(lines)
	return lines
}

// serve opens the dependencies, mounts every unit and serves until ctx ends. The shell drains
// in-flight requests itself (apix.Server.Serve); apid closes its dependencies after it returns.
func serve(ctx context.Context, cfg config, b *builder, list []mount) (err error) {
	startup, endStartup := context.WithTimeout(ctx, startupTimeout)
	defer endStartup()
	docs, err := docstore.Open(startup, cfg.firestore)
	if err != nil {
		return errors.New("could not open Firestore")
	}
	defer func() { err = errors.Join(err, docs.Close()) }()
	redis, err := redisx.New(cfg.redis)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, redis.Close()) }()
	b.Docs, b.Redis = docs, redis
	if cfg.hasFlagStore {
		flags, flagErr := docstore.Open(startup, cfg.flagStore)
		if flagErr != nil {
			return errors.New("could not open the flag database")
		}
		defer func() { err = errors.Join(err, flags.Close()) }()
		b.FlagDocs = flags
	}
	registry := prometheus.NewRegistry()
	b.Metrics, b.Gatherer = registry, registry

	units, err := b.mountAll(list)
	if err != nil {
		return err
	}
	if cutoverErr := refuseUnfencedCutover(cfg, units); cutoverErr != nil {
		return cutoverErr
	}
	server, err := newServer(cfg, b, registry)
	if err != nil {
		return err
	}
	for _, m := range units {
		if err := server.Mount(m.unit); err != nil {
			return fmt.Errorf("mount_%s.go: %w", m.file, err)
		}
	}
	return server.Serve(ctx)
}

func newServer(cfg config, b *builder, registry *prometheus.Registry) (*apix.Server, error) {

	fences, err := authfences.Fences(cfg.byokPepper, b.Docs, b.Clock, b.Metrics)
	if err != nil {
		return nil, fmt.Errorf("auth fences: %w", err)
	}
	cfg.shell.Fences = fences
	auth, err := authenticators(cfg, b.Clock)
	if err != nil {
		return nil, err
	}
	if localStaging(cfg) {
		developer, authErr := stagedDeveloperAuth(b)
		if authErr != nil {
			return nil, authErr
		}
		auth[apix.AuthDevAPIKey] = developer
	}
	gate, err := apigate.New(b.Docs, 5*time.Second)
	if err != nil {
		return nil, err
	}
	limiter, err := apiratelimit.New(b.Redis, cfg.rate)
	if err != nil {
		return nil, err
	}
	server, err := apix.New(cfg.shell, auth, gate, limiter, registry, b.Clock, b.Log)
	if err != nil {
		return nil, err
	}
	if err := server.AddReadiness("firestore", gate.Ready); err != nil {
		return nil, err
	}
	if err := server.AddReadiness("redis", limiter.Ready); err != nil {
		return nil, err
	}
	return server, nil
}
