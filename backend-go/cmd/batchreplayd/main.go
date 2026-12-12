// Command batchreplayd serves the offline batch replay protocol on IPv4 loopback.
package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"runtime/debug"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5"
)

type config struct {
	listen, database, fixtures, sha, emulator, seedEndpoint string
}

func main() {
	var cfg config
	flag.StringVar(&cfg.listen, "listen", "127.0.0.1:0", "IPv4 loopback listener")
	flag.StringVar(&cfg.database, "database", "", "private local Postgres URL with create database rights")
	flag.StringVar(&cfg.fixtures, "fixtures", "", "path to the pinned batch replay fixtures directory")
	flag.StringVar(&cfg.sha, "sha", revision(), "implementation commit")
	flag.StringVar(&cfg.emulator, "firestore", os.Getenv("BATCH_REPLAY_FIRESTORE_PROXY"), "loopback Firestore meter endpoint")
	flag.StringVar(&cfg.seedEndpoint, "firestore-seed", "", "direct loopback Firestore endpoint for setup and observations")
	flag.Parse()
	if cfg.emulator == "" {
		cfg.emulator = cfg.seedEndpoint
	}
	if flag.NArg() != 0 {
		slog.Error("unexpected positional arguments")
		os.Exit(2)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := serve(ctx, cfg)
	stop()
	if err != nil {
		// Do not log client payloads, locators, or database diagnostics.
		slog.Error("offline replay server failed")
		os.Exit(2)
	}
}

func revision() string {
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, setting := range info.Settings {
			if setting.Key == "vcs.revision" {
				return setting.Value
			}
		}
	}
	return ""
}

func validLocal(address string) bool {
	host, port, err := net.SplitHostPort(address)
	_, portErr := strconv.ParseUint(port, 10, 16)
	return err == nil && portErr == nil && host == "127.0.0.1"
}

func localDatabase(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "postgres" || !validLocal(u.Host) || u.Path != "/postgres" ||
		u.User == nil || u.User.Username() == "" || u.Fragment != "" || u.RawQuery != "sslmode=disable" {
		return nil, errors.New("use a private local Postgres URL")
	}
	return u, nil
}

func serve(ctx context.Context, cfg config) (err error) {
	_, hexErr := hex.DecodeString(cfg.sha)
	if !validLocal(cfg.listen) || len(cfg.sha) != 40 || hexErr != nil ||
		strings.ToLower(cfg.sha) != cfg.sha || cfg.fixtures == "" {
		return errors.New("invalid replay configuration")
	}
	database, err := localDatabase(cfg.database)
	if err != nil {
		return err
	}
	bootstrap, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	caseURL, cleanup, err := openDatabase(bootstrap, database)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, cleanup()) }()
	store, err := openReplayDatabase(bootstrap, caseURL, cfg.emulator, cfg.seedEndpoint)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, store.close()) }()
	lc := net.ListenConfig{}
	listener, err := lc.Listen(ctx, "tcp4", cfg.listen)
	if err != nil {
		return err
	}
	defer func() {
		if closeErr := listener.Close(); !errors.Is(closeErr, net.ErrClosed) {
			err = errors.Join(err, closeErr)
		}
	}()
	addr, ok := listener.Addr().(*net.TCPAddr)
	if !ok {
		return errors.New("expected a TCP listener")
	}
	meter, err := openMeter(bootstrap, database.String(), caseURL)
	if err != nil {
		return err
	}
	defer meter.close(ctx)
	p := &protocol{fixtures: cfg.fixtures, sha: cfg.sha, replay: store, meter: meter}
	server := &http.Server{
		BaseContext: func(net.Listener) context.Context { return ctx },
		Handler:     p.routes(), ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 30 * time.Second,
		WriteTimeout: 30 * time.Second, IdleTimeout: 5 * time.Second,
	}
	if encodeErr := json.NewEncoder(os.Stdout).Encode(map[string]int{"port": addr.Port}); encodeErr != nil {
		return encodeErr
	}
	shutdownDone := make(chan struct{})
	stop := context.AfterFunc(ctx, func() {
		defer close(shutdownDone)
		grace, cancel := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
		if shutdownErr := server.Shutdown(grace); shutdownErr != nil {
			if closeErr := server.Close(); closeErr != nil {
				slog.Error("could not close replay listener")
			}
		}
	})
	err = server.Serve(listener)
	if !stop() {
		<-shutdownDone
	}
	if errors.Is(err, http.ErrServerClosed) {
		return p.result()
	}
	return err
}

func openDatabase(ctx context.Context, u *url.URL) (string, func() error, error) {
	conn, err := pgx.Connect(ctx, u.String())
	if err != nil {
		return "", nil, err
	}
	name := "batchreplay_" + strings.ToLower(rand.Text())
	if _, err := conn.Exec(ctx, "CREATE DATABASE "+pgx.Identifier{name}.Sanitize()); err != nil {
		return "", nil, errors.Join(err, conn.Close(ctx))
	}
	cleanup := func() error {
		c, cancel := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
		_, err := conn.Exec(c, "DROP DATABASE IF EXISTS "+pgx.Identifier{name}.Sanitize()+" WITH (FORCE)")
		return errors.Join(err, conn.Close(c))
	}
	copyURL := *u
	copyURL.Path = "/" + name
	return copyURL.String(), cleanup, nil
}
