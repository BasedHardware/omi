package main

import (
	"bytes"
	"context"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const benchPath = "/__bench/"

// ageSQL moves the whole session log back by $1 seconds, which is what waiting that long does
// to every lease, hold and retry in it. Capture times are recorded facts and stay.
const ageSQL = `DO $$ DECLARE c record; BEGIN
	FOR c IN SELECT table_name, string_agg(format('%1$I = %1$I - interval ''SECONDS seconds''', column_name), ',') AS moves
		FROM information_schema.columns JOIN information_schema.tables USING (table_schema, table_name)
		WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND data_type = 'timestamp with time zone'
			AND is_generated = 'NEVER' AND table_name NOT LIKE '%migration%'
		GROUP BY table_name
	LOOP EXECUTE format('UPDATE %I SET ', c.table_name) || c.moves; END LOOP;
END $$`

// benchRowsSQL is what the session log knows about one owner's audio.
const benchRowsSQL = `SELECT COALESCE(json_agg(to_jsonb(c) || jsonb_build_object('conversation_id', s.conversation_id,
		'session_deleted_at', s.deleted_at, 'empty_at', s.empty_at, 'revision', s.revision, 'flushed', s.flushed)), '[]')::text
	FROM session_chunks c LEFT JOIN sessions s ON s.uid = c.uid AND s.session_id = c.session_id WHERE c.uid = $1`

// TestServeRecordingBench runs the real workerd session runtime for backend/testing/lifecycle_sim,
// which calls its passes one at a time and kills this process between and inside them. Storage and
// Cloud Tasks answer on loopback, and the bench's compute caller needs no Google identity.
func TestServeRecordingBench(t *testing.T) {
	dir := os.Getenv("OMI_RECORDING_BENCH_DIR")
	if dir == "" {
		t.Skip("started by backend/testing/lifecycle_sim")
	}
	ctx, stop := signal.NotifyContext(t.Context(), syscall.SIGTERM)
	defer stop()
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	createBenchDatabase(t, os.Getenv("DATABASE_URL"))
	cfg, err := readConfig(os.LookupEnv, false)
	if err != nil {
		t.Fatal(err)
	}
	cfg.firestoreEmulator = serveFaultyFirestore(t, os.Getenv("FIRESTORE_EMULATOR_HOST"), os.Getenv("OMI_RECORDING_BENCH_GOOGLE_URL"))
	t.Setenv("FIRESTORE_EMULATOR_HOST", cfg.firestoreEmulator) // the client reads this before its options
	q, err := queue.Open(ctx, cfg.databaseURL, cfg.policy, cfg.session.profile.kinds(), nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer q.Close()
	if err = migrateWorkerd(ctx, q, cfg.databaseURL, logger); err != nil {
		t.Fatal(err)
	}
	runtime, err := openSessionRuntime(ctx, ctx, cfg, q, prometheus.NewRegistry(), logger,
		option.WithEndpoint(os.Getenv("OMI_RECORDING_BENCH_GOOGLE_URL")), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	defer runtime.close()
	pool, err := pgxpool.New(ctx, cfg.databaseURL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()

	caller := batchComputeEndpoint{compute: runtime.gpu, caller: func(context.Context, string) int { return http.StatusOK }}
	mux := http.NewServeMux()
	mux.Handle("/", runtime.handler)
	mux.Handle(batchComputePath, caller.routes())
	registerSessionPrivacy(mux, caller, runtime.privacy)
	registerRecordRetention(mux, caller, runtime.store)
	registerSessionCoverDue(mux, caller, runtime.store)
	mountBenchControl(mux, runtime, pool)

	var config net.ListenConfig
	listener, err := config.Listen(ctx, "tcp", os.Getenv("OMI_RECORDING_BENCH_ADDRESS"))
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewUnstartedServer(mux)
	if err := server.Listener.Close(); err != nil {
		t.Fatal(err)
	}
	server.Listener = listener
	server.StartTLS()
	defer server.Close()
	certificate := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	if err := os.WriteFile(filepath.Join(dir, "cert.pem.tmp"), certificate, 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(filepath.Join(dir, "cert.pem.tmp"), filepath.Join(dir, "cert.pem")); err != nil {
		t.Fatal(err)
	}
	<-ctx.Done()
}

// serveFaultyFirestore stands between workerd and the emulator. Each commit asks the bench whether
// this is the one to break: the process dies just before or just after it, its reply is lost, or
// every commit fails until the pass that asked for it is over.
func serveFaultyFirestore(t *testing.T, emulator, bench string) string {
	t.Helper()
	var protocols http.Protocols
	protocols.SetUnencryptedHTTP2(true)
	proxy := httputil.NewSingleHostReverseProxy(&url.URL{Scheme: "http", Host: emulator})
	proxy.Transport, proxy.FlushInterval = &http.Transport{Protocols: &protocols}, -1
	proxy.ErrorLog = slog.NewLogLogger(slog.DiscardHandler, slog.LevelError)
	proxy.ModifyResponse = func(response *http.Response) error {
		if !strings.HasSuffix(response.Request.URL.Path, "/BeginTransaction") {
			return nil
		}
		body, err := io.ReadAll(response.Body)
		response.Body = io.NopCloser(bytes.NewReader(body))
		return errors.Join(err, noteTransaction(body))
	}
	unavailable := func(w http.ResponseWriter) {
		w.Header().Set("Content-Type", "application/grpc")
		w.Header().Set("Grpc-Status", "14")
		w.Header().Set("Grpc-Message", "injected")
	}
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.HasSuffix(r.URL.Path, "/Commit") {
			proxy.ServeHTTP(w, r)
			return
		}
		switch commitFault(r.Context(), bench) {
		case "before":
			os.Exit(1)
		case "after":
			proxy.ServeHTTP(httptest.NewRecorder(), r)
			os.Exit(1)
		case "lost":
			proxy.ServeHTTP(httptest.NewRecorder(), r)
			unavailable(w)
		case "error":
			unavailable(w)
		default:
			proxy.ServeHTTP(w, r)
		}
	}))
	server.Config.Protocols = &protocols
	server.Start()
	t.Cleanup(server.Close)
	return server.Listener.Addr().String()
}

// noteTransaction saves the id in a BeginTransaction reply: five bytes of gRPC framing, then one
// field of bytes. The emulator keeps a dead worker's locks until the bench rolls it back.
func noteTransaction(body []byte) error {
	const head = 7
	if len(body) < head {
		return nil
	}
	file, err := os.OpenFile(filepath.Join(os.Getenv("OMI_RECORDING_BENCH_DIR"), "go-transactions"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, err = fmt.Fprintf(file, "%x\n", body[head:min(len(body), head+int(body[head-1]))])
	return errors.Join(err, file.Close())
}

func commitFault(ctx context.Context, bench string) string {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, bench+benchPath+"commit", http.NoBody)
	if err != nil {
		return ""
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		return ""
	}
	mode, err := io.ReadAll(response.Body)
	if errors.Join(err, response.Body.Close()) != nil {
		return ""
	}
	return string(mode)
}

func createBenchDatabase(t *testing.T, target string) {
	t.Helper()
	parsed, err := url.Parse(target)
	if err != nil {
		t.Fatal(err)
	}
	name := strings.TrimPrefix(parsed.Path, "/")
	parsed.Path = "/postgres"
	conn, err := pgx.Connect(t.Context(), parsed.String())
	if err != nil {
		t.Fatal(err)
	}
	if os.Getenv("OMI_RECORDING_BENCH_FRESH") != "" {
		if _, err = conn.Exec(t.Context(), "DROP DATABASE IF EXISTS "+pgx.Identifier{name}.Sanitize()+" WITH (FORCE)"); err != nil {
			t.Fatal(err)
		}
	}
	_, err = conn.Exec(t.Context(), "CREATE DATABASE "+pgx.Identifier{name}.Sanitize())
	if failure, ok := errors.AsType[*pgconn.PgError](err); err != nil && (!ok || failure.Code != "42P04") {
		t.Fatal(err)
	}
	if err := conn.Close(t.Context()); err != nil {
		t.Fatal(err)
	}
}

func mountBenchControl(mux *http.ServeMux, runtime *sessionRuntime, pool *pgxpool.Pool) {
	// The passes sessionRuntime.run repeats on its tickers.
	passes := map[string]func(context.Context) error{
		"publish": runtime.publish, "summary": runtime.summarize, "retention_seed": runtime.retentionPass,
		"session_audio": runtime.saveAudio, "promote": runtime.promote, "compute_expiry": runtime.expireCompute,
		"reopen_hidden": runtime.store.ReopenHidden, "privacy_purge": runtime.purger.pass,
		"privacy_refresh": func(ctx context.Context) error { return runtime.privacy.Refresh(ctx, runtime.writer.Docs) },
	}
	answer := func(w http.ResponseWriter, body string, err error) {
		status := http.StatusOK
		if err != nil {
			status, body = http.StatusInternalServerError, err.Error()
		}
		w.WriteHeader(status)
		if _, err := w.Write([]byte(body)); err != nil {
			slog.Warn("bench answer lost")
		}
	}
	mux.HandleFunc("POST "+benchPath+"pass/{name}", func(w http.ResponseWriter, r *http.Request) {
		pass, ok := passes[r.PathValue("name")]
		if !ok {
			http.NotFound(w, r)
			return
		}
		answer(w, "", pass(r.Context()))
	})
	mux.HandleFunc("POST "+benchPath+"age/{seconds}", func(w http.ResponseWriter, r *http.Request) {
		_, err := pool.Exec(r.Context(), strings.ReplaceAll(ageSQL, "SECONDS", r.PathValue("seconds")))
		answer(w, "", err)
	})
	mux.HandleFunc("GET "+benchPath+"rows/{uid}", func(w http.ResponseWriter, r *http.Request) {
		var body string
		err := pool.QueryRow(r.Context(), benchRowsSQL, r.PathValue("uid")).Scan(&body)
		answer(w, body, err)
	})
}
