//go:build seqsearch

// Package main drives the real session worker with generated event sequences. run.sh
// overlays these files on cmd/workerd as test files, so no product file changes.
package main

import (
	"bufio"
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"cloud.google.com/go/firestore"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/tools/seqsearch"
)

const (
	uid     = "local-dev-user" // the only owner that the Python lab accepts
	secret  = "0123456789abcdef0123456789abcdef"
	project = "demo-lab-seqsearch"
	// captureBase is when the first recording starts; a sequence begins nine hours later.
	captureBase = 1_800_000_000
)

// base is the worker's configuration. Every outside address in it is synthetic.
const base = `ENCRYPTION_SECRET=` + secret + `
	GO_BATCH_SESSION_BUCKET=synthetic GO_BATCH_SESSION_NAMESPACE=batch_pipeline_seqsearch
	GO_BATCH_COMPUTE_AUDIENCE=https://example.com GO_BATCH_COMPUTE_SUBJECT=1 MODULATE_API_KEY=synthetic SONIOX_API_KEY=synthetic
	GO_BATCH_SESSION_NATIVE_RECORD=on GO_BATCH_SAVE_SESSION_AUDIO=off GO_BATCH_SESSION_SUMMARY_QUEUE=projects/p/locations/l/queues/q
	GO_BATCH_SESSION_SUMMARY_HANDLER=https://example.com/v2/enrichment/run
	GO_BATCH_SESSION_SUMMARY_INVOKER=tasks@example.iam.gserviceaccount.com `

var begin = time.Unix(captureBase, 0).Add(9 * time.Hour)

type world struct {
	t         *testing.T
	trace     bool
	base, ctx context.Context // the whole run, and one worker's life
	project   string
	env       map[string]string
	server    *url.URL // the real database
	admin     *pgxpool.Pool
	wipe      string           // empties every table that a migration left empty
	docs      *grpc.ClientConn // the real emulator
	host      string           // and its address
	raw       *firestore.Client
	people    convwritestore.Store
	caller    apix.Call
	codec     crypt.Codec
	net       *fakeNet
	serial    atomic.Int64
	builder   io.Writer      // the Python card builder's input, or nil
	built     *bufio.Scanner // its answers

	rt     *sessionRuntime
	q      *queue.Store
	faults *faults
	stop   context.CancelFunc
	shut   func() error
	unplug func() // closes the proxies

	soFar
}

// soFar is what one sequence did so far.
type soFar struct {
	m       *seqsearch.Model
	reports []report
	noted   map[string][]string
	runs    map[string]int
	closed  map[int]bool
	edits   int
	// What the transcriber does next, the route of every piece the phone ever tried to
	// send, and what the phone polls for it.
	hear, routes, handles map[seqsearch.Piece]string
}

func nothingYet() soFar {
	type names = map[seqsearch.Piece]string
	return soFar{seqsearch.NewModel(), nil, map[string][]string{}, map[string]int{}, map[int]bool{}, 0, names{}, names{}, names{}}
}

func must[T any](v T, err error) T {
	if err != nil {
		panic(err)
	}
	return v
}

// sealOff makes sure that nothing leaves this machine. A client that dials past the fakes
// goes to a closed local port instead of the real service.
func sealOff(t *testing.T) {
	for _, name := range []string{"HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"} {
		t.Setenv(name, "http://127.0.0.1:1")
	}
	t.Setenv("NO_PROXY", "127.0.0.1,localhost")
	t.Setenv("no_proxy", "")
	to := must(http.ProxyFromEnvironment(httptest.NewRequest(http.MethodGet, "https://firestore.googleapis.com", nil)))
	if to == nil || to.Host != "127.0.0.1:1" {
		t.Fatal("outside services are still reachable")
	}
	for _, name := range []string{"TEST_DATABASE_URL", docstoretest.HostEnv} {
		if !regexp.MustCompile(`(^|//|@)(127\.0\.0\.1|localhost):`).MatchString(os.Getenv(name)) {
			t.Fatalf("%s must name this machine", name)
		}
	}
}

func openWorld(t *testing.T) *world {
	sealOff(t)
	ctx := context.Background()
	w := &world{t: t, base: ctx, project: fmt.Sprintf("%s-%d", project, os.Getpid()), codec: crypt.New(secret),
		host: os.Getenv(docstoretest.HostEnv), env: map[string]string{}, server: must(url.Parse(pgtest.New(t)))}
	w.net = &fakeNet{dead: func() bool { return w.faults.isDead() }, hear: func(piece seqsearch.Piece) string {
		w.m.Of(piece).Sends++
		w.m.Of(piece).Vendor++
		how := w.behavior(piece)
		w.m.Of(piece).Answered(how, false)
		return how
	}}

	// A database of its own whose now() and clock_timestamp() read the virtual clock.
	server, name := w.server, strings.TrimPrefix(w.server.Path, "/")
	setup := must(pgx.Connect(ctx, server.String()))
	must(setup.Exec(ctx, "CREATE TABLE public.seq_clock(origin timestamptz, virtual timestamptz);ALTER DATABASE "+name+
		" SET search_path=public,pg_catalog;ALTER DATABASE "+name+" SET jit=off"))
	for name, volatility := range map[string]string{"clock_timestamp": "VOLATILE", "statement_timestamp": "STABLE", "transaction_timestamp": "STABLE", "now": "STABLE"} {
		must(setup.Exec(ctx, fmt.Sprintf(`CREATE FUNCTION public.%[1]s() RETURNS timestamptz LANGUAGE sql %[2]s AS $$ SELECT COALESCE(
			(SELECT virtual+(pg_catalog.%[1]s()-origin)/%[3]d FROM public.seq_clock), pg_catalog.%[1]s()) $$`, name, volatility, time.SeqRate)))
	}
	setup.Close(ctx)
	w.admin = must(pgxpool.New(ctx, server.String()))
	t.Cleanup(w.admin.Close)

	// These clients belong to people and to the voice service. They bypass the faults.
	direct := docstore.Config{Project: w.project, Emulator: w.host}
	w.raw = docstoretest.Raw(t, direct)
	w.people = convwritestore.Store{DB: must(docstore.Open(ctx, direct)), Clock: clock.System{}, Codec: w.codec}
	w.caller = apitest.CallForTest(t, uid)

	credentials := t.TempDir() + "/credentials.json"
	os.WriteFile(credentials, []byte(`{"type":"authorized_user","client_id":"synthetic","client_secret":"synthetic","refresh_token":"synthetic"}`), 0o600)
	t.Setenv("GOOGLE_APPLICATION_CREDENTIALS", credentials)
	t.Setenv(docstoretest.HostEnv, w.host) // restores it; every worker gets its own proxy
	w.net.install()
	w.docs = must(grpc.NewClient(w.host, grpc.WithTransportCredentials(insecure.NewCredentials())))
	for _, setting := range strings.Fields(base + *settings) {
		k, v, _ := strings.Cut(setting, "=")
		w.env[k] = v
	}
	w.env["GO_BATCH_SESSION_EDGE_KEY"] = string(grantSecret)
	w.env["FIRESTORE_PROJECT"] = w.project
	w.openQueue(nil)
	if err := errors.Join(w.q.Migrate(w.ctx), migrateSession(w.ctx, server.String())); err != nil {
		t.Fatal(err)
	}
	w.q.Close()
	w.unplug()
	w.wipe = w.wiper()
	if *python != "" {
		w.openBuilder(*python)
	}
	return w
}

// openBuilder starts the Python card builder on the same emulator project.
func (w *world) openBuilder(python string) {
	c := exec.Command(python, "-m", "testing.pipeline_lab.scenario.builder_loop", w.t.TempDir())
	c.Dir, c.Stderr = os.Getenv("SEQSEARCH_ROOT")+"/../backend", os.Stderr
	c.Env = append(os.Environ(), docstoretest.HostEnv+"="+w.host, "OMI_PIPELINE_LAB_PROJECT_ID="+w.project, "OMI_PIPELINE_LAB_REDIS_DB="+fmt.Sprint(1+os.Getpid()%200))
	w.builder, w.built = must(c.StdinPipe()), bufio.NewScanner(must(c.StdoutPipe()))
	must(0, c.Start())
	w.t.Cleanup(func() { c.Process.Kill(); c.Wait() })
}

// build lets the card builder do all that is due, or start over.
func (w *world) build(order string) {
	if w.builder == nil {
		return
	}
	fmt.Fprintln(w.builder, order)
	if !w.built.Scan() {
		panic("the card builder stopped")
	}
}

func (w *world) wiper() string {
	rows := must(w.admin.Query(w.base, "SELECT tablename::text FROM pg_catalog.pg_tables WHERE schemaname='public' AND tablename<>'seq_clock' ORDER BY 1"))
	empty := slices.DeleteFunc(must(pgx.CollectRows(rows, pgx.RowTo[string])), func(table string) bool {
		return must(w.admin.Exec(w.base, "SELECT 1 FROM "+table+" LIMIT 1")).RowsAffected() > 0
	})
	return "TRUNCATE " + strings.Join(empty, ",") + " RESTART IDENTITY"
}

// openQueue plugs a new worker in behind new faults. A fault that was armed for the last
// worker and did not fire yet waits for this one.
func (w *world) openQueue(last *faults) config {
	w.faults = &faults{busy: make(chan struct{}, 1), database: "projects/" + w.project + "/databases/(default)"}
	if last != nil {
		w.faults.armed, w.faults.left, w.faults.kill = last.armed, last.left, last.kill
	}
	postgres, firestore, unplug := plugIn(w.faults, w.server.Host, w.docs)
	proxied := *w.server
	proxied.Host = postgres
	w.env["DATABASE_URL"], w.env["emulator"], w.unplug = proxied.String(), firestore, unplug
	os.Setenv(docstoretest.HostEnv, firestore)

	cfg := must(readConfig(func(k string) (string, bool) { v, ok := w.env[k]; return v, ok }, false))
	cfg.policy.ExtraConns = cfg.session.vendorConcurrency
	w.ctx, w.stop = context.WithCancel(w.base)
	w.faults.onKill = w.stop
	registry := prometheus.NewRegistry()
	kinds := cfg.session.profile.kinds()
	w.q = must(queue.Open(w.ctx, cfg.databaseURL, cfg.policy, kinds, newQueueMetrics(registry, kinds, cfg.policy.GateAbandoned), clock.System{}))
	return cfg
}

// start opens a worker the way serve does.
func (w *world) start() {
	cfg := w.openQueue(w.faults)
	out := io.Discard
	if w.trace {
		out = os.Stderr
	}
	logger := slog.New(slog.NewTextHandler(out, nil))
	slog.SetDefault(logger)
	w.rt = must(openSessionRuntime(w.ctx, w.ctx, cfg, w.q, prometheus.NewRegistry(), logger))
	w.rt.gpu.shutdownCall = time.Millisecond
	// This reader's client library ignores the emulator variable and would dial Google.
	deletions := must(docstore.OpenDeletionReader(w.ctx, docstore.Config{Project: w.project, Emulator: w.env["emulator"]}))
	w.rt.store.ReadDeletion = deletions.Deleted
	w.shut = deletions.Close
}

func (w *world) halt() {
	if w.rt == nil {
		return
	}
	w.stop()
	rt, q, shut, unplug := w.rt, w.q, w.shut, w.unplug
	release := func() { shut(); rt.close(); q.Close(); unplug() }
	w.rt = nil
	if !w.faults.isDead() {
		release()
		return
	}
	w.faults.rollback()
	go release() // a call that a dead worker left behind may hold a connection for minutes
}

func (w *world) reset() {
	w.halt()
	w.faults = nil
	w.net.reset()
	must(w.admin.Exec(w.base, w.wipe))
	r := must(http.NewRequest(http.MethodDelete, "http://"+w.host+"/emulator/v1/projects/"+w.project+"/databases/(default)/documents", nil))
	response := must((&http.Client{Transport: &http.Transport{DisableKeepAlives: true}}).Do(r))
	response.Body.Close()
	w.clock(begin)
	w.soFar = nothingYet()
	w.serial.Store(0)
	w.build("reset")
	must(w.raw.Doc("users/"+uid).Set(w.base, map[string]any{"data_protection_level": "standard"}))
	w.start()
}

func (w *world) clock(t time.Time) {
	time.SeqSet(t)
	origin, virtual := time.SeqSQL()
	must(w.admin.Exec(w.base, `WITH gone AS (DELETE FROM seq_clock) INSERT INTO seq_clock
		SELECT pg_catalog.to_timestamp($1::bigint/1000000)+$1::bigint%1000000*interval '1 microsecond',
		pg_catalog.to_timestamp($2::bigint/1000000)+$2::bigint%1000000*interval '1 microsecond'`, origin, virtual))
}

func (w *world) behavior(piece seqsearch.Piece) string {
	how := cmp.Or(w.hear[piece], seqsearch.HearWords)
	if how != seqsearch.HearBroken {
		delete(w.hear, piece)
	}
	return how
}

func captureAt(p seqsearch.Piece) float64 {
	return captureBase + float64(seqsearch.Recordings[p.Rec].Start+p.Offset())
}

func pieceAt(at float64) seqsearch.Piece {
	return seqsearch.All[slices.IndexFunc(seqsearch.All, func(p seqsearch.Piece) bool { return captureAt(p) == at })]
}

func ends(rec int) float64 {
	return captureAt(seqsearch.Piece{Rec: rec, N: seqsearch.Pieces - 1}) + seqsearch.PieceSeconds
}

// piecesOf lists a recording's pieces.
func piecesOf(rec int) []seqsearch.Piece {
	return seqsearch.All[rec*seqsearch.Pieces:][:seqsearch.Pieces]
}

func liveID(rec int) string { return fmt.Sprintf("streamed-%d", rec) }

// stream is the voice service: it writes the live conversation with provisional words.
func (w *world) stream(rec int) {
	if seqsearch.Recordings[rec].Lane == seqsearch.Phone || w.m.Live[rec] {
		return
	}
	w.m.Live[rec] = true
	start := time.Unix(int64(captureAt(piecesOf(rec)[0])), 0).UTC()
	var lines []any
	for _, p := range piecesOf(rec) {
		at := float64(p.Offset())
		lines = append(lines, map[string]any{"id": "line-" + p.LiveToken(), "text": seqsearch.Say(p.LiveToken()),
			"start": at + 0.7, "end": at + 2.2, "speaker": "SPEAKER_00", "speaker_id": int64(0), "is_user": false, "person_id": nil})
	}
	doc := map[string]any{"id": liveID(rec), "uid": uid, "status": "in_progress", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": time.Unix(int64(ends(rec)), 0).UTC(), "source": "omi", "language": "en",
		"client_device_id": seqsearch.Recordings[rec].Device, "sync_content_revision": int64(1), "transcript_segments": lines, "structured": map[string]any{"title": "", "overview": ""}}
	if seqsearch.Recordings[rec].Lane == seqsearch.Live {
		doc["recording"] = true
	}
	must(w.doc(liveID(rec)).Set(w.base, doc))
}

func (w *world) doc(id string) *firestore.DocumentRef {
	return w.raw.Collection("users").Doc(uid).Collection("conversations").Doc(id)
}

func (w *world) close(rec int) {
	lane := seqsearch.Recordings[rec].Lane
	if lane == seqsearch.Phone || w.closed[rec] {
		return
	}
	w.stream(rec)
	w.closed[rec] = true
	must(w.doc(liveID(rec)).Update(w.base, []firestore.Update{{Path: "status", Value: "completed"}, {Path: "record_audio_closed", Value: true}}))
	if lane == seqsearch.Native { // the server seals by sending what it has again, with the end
		for _, p := range piecesOf(rec) {
			if w.m.Of(p).Accepted {
				w.upload(p, 1, w.routes[p])
			}
		}
	}
}

func (w *world) upload(from seqsearch.Piece, n int, route string) {
	rec, recording := from.Rec, seqsearch.Recordings[from.Rec]
	w.stream(rec)
	if recording.Lane == seqsearch.Native {
		n = 1
	}
	var chunks, keys []any
	sent := piecesOf(rec)[from.N:min(from.N+max(n, 1), seqsearch.Pieces)]
	for _, p := range sent {
		// A sender keeps its choice when it repeats a piece.
		w.routes[p] = cmp.Or(w.routes[p], route)
		way, at, audio := w.routes[p], captureAt(p), pieceWAV(p)
		meta := map[string]any{"engine_epoch": 1, "source": "omi", "language": "en", "client_device_id": recording.Device, "fresh": recording.Lane != seqsearch.Phone}
		if recording.Lane == seqsearch.Native {
			meta["conversation_id"] = liveID(rec)
		}
		if p.Silent() {
			way = "gpu"
		} else if way != "gpu" {
			meta["vendor_spans"] = []any{map[string]any{"start": 0.5, "end": 2.5}}
		}
		chunks = append(chunks, map[string]any{"wav": audio, "capture_at": at, "route": way, "meta": meta})
		keys = append(keys, string(session.Key(uid, at, sha256.Sum256(audio))))
	}
	body := map[string]any{"version": 1, "total_files": 1, "lane": "fresh", "chunk_keys": keys, "chunks": chunks}
	if recording.Lane == seqsearch.Native {
		body["kind"] = "native_record"
		body["record_ranges"] = []any{map[string]any{"start": captureAt(piecesOf(rec)[0]), "end": ends(rec), "revision": 1}}
		if w.closed[rec] {
			body["finish"] = map[string]any{"job_id": "seal", "revision": 1, "upload_revision": 1, "sealed_at": ends(rec)}
		}
	}
	code, out := w.edge(http.MethodPost, sessionAdmissionPath, ":platform", body)
	if code == http.StatusOK {
		for _, p := range sent {
			w.m.Of(p).Accepted = true
			w.handles[p] = out["upload_id"].(string)
		}
	} else if code < 500 {
		w.t.Fatalf("the worker refused %v with %d", from, code)
	}
}

// edge calls the worker as the signed front end does.
func (w *world) edge(method, path, funding string, body any) (int, map[string]any) {
	subject := base64.RawURLEncoding.EncodeToString([]byte(uid)) + fmt.Sprintf(":%d", time.Now().Unix()+50) + funding
	return w.call(w.rt.handler, method, path, body, map[string]string{
		"X-Omi-Session-Owner": signOwner(method, path, subject),
		// The front end's own decision that this owner's plan pays for the audio.
		sessionAllowanceHeader: signAllowance(subject, "funded:"+time.Now().UTC().Format("2006-01"))})
}

func (w *world) vendors() {
	for _, route := range slices.Sorted(maps.Keys(w.rt.vendors)) {
		w.note("replay", w.rt.gpu.replayVendor(w.ctx, route))
		for range 4 {
			var group sync.WaitGroup
			claimed, err := w.rt.gpu.startVendor(w.ctx, route, w.rt.vendors[route], make(chan struct{}, 1), &group)
			done := make(chan struct{})
			go func() { group.Wait(); close(done) }()
			select {
			case <-done:
			case <-w.ctx.Done(): // it died, and its calls with it
				return
			}
			w.note("vendor", err)
			if !claimed {
				break
			}
		}
	}
}

// pass runs one of the worker's periodic passes, as sessionRuntime.run does.
func (w *world) pass(name string) {
	passes := map[string]func(context.Context) error{"publish": w.rt.publish, "summary": w.rt.summarize,
		"expire": w.rt.expireCompute, "reopen": w.rt.store.ReopenHidden,
		"promote": func(ctx context.Context) error { return errors.Join(w.rt.retentionPass(ctx), w.rt.promote(ctx)) }}
	w.note(name, passes[name](w.ctx))
}

func (w *world) note(what string, err error) {
	if err != nil && w.trace {
		w.t.Logf("    %s: %v", what, err)
	}
}

// notes is the notes model with its queue: it answers wakes, and when sweep is set also the
// requests whose wake was lost, as the consumer's own sweep does.
func (w *world) notes(sweep bool) {
	w.net.mu.Lock()
	woken := w.net.woken
	w.net.woken = map[string]bool{}
	w.net.mu.Unlock()
	for _, request := range must(w.raw.Collection("sync_reprocess_outbox").Documents(w.base).GetAll()) {
		row := request.Data()
		id, _ := row["conversation_id"].(string)
		if row["dormant"] == true || id == "" || !sweep && !woken[request.Ref.ID] {
			continue
		}
		snap, err := w.doc(id).Get(w.base)
		if err != nil || snap.Data()["deleted"] == true {
			continue
		}
		w.noted[id] = w.card(snap).Tokens
		w.runs[id]++
		patch := map[string]any{"summary_output_present": true, "structured": map[string]any{"overview": "Synthetic notes."}}
		if user, _ := snap.Data()["user_title"].(string); user == "" {
			patch["structured"].(map[string]any)["title"] = "Synthetic title"
		}
		must(snap.Ref.Set(w.base, patch, firestore.MergeAll))
		must(request.Ref.Set(w.base, map[string]any{"dormant": true, "summary_seen": true, "due_at": nil, "dispatch": nil}, firestore.MergeAll))
	}
}

// card reads a conversation as an app would show it.
func (w *world) card(snap *firestore.DocumentSnapshot) seqsearch.Card {
	doc := snap.Data()
	c := seqsearch.Card{ID: snap.Ref.ID, People: map[string]string{}, Lines: map[string]string{}, Noted: w.noted[snap.Ref.ID], NoteRuns: w.runs[snap.Ref.ID]}
	notes, _ := doc["structured"].(map[string]any)
	c.Title, _ = notes["title"].(string)
	c.Busy = doc["status"] == "processing" || doc["status"] == "in_progress"
	stored := doc["transcript_segments"]
	if raw, ok := stored.([]byte); ok {
		stored = map[string]any{"base64": base64.StdEncoding.EncodeToString(raw)}
	}
	transcript := crypt.Transcript{Segments: must(json.Marshal(stored)), Compressed: doc["transcript_segments_compressed"] == true}
	for _, raw := range must(w.codec.Decode(uid, transcript)) {
		var line struct {
			ID, Text string
			Person   string `json:"person_id"`
		}
		json.Unmarshal(raw, &line)
		for _, token := range seqsearch.Tokens(line.Text) {
			c.Tokens = append(c.Tokens, token)
			c.People[token], c.Lines[token] = line.Person, line.ID
		}
	}
	if doc["v3_derived"] == true {
		c.Noted, c.Finished = c.Tokens, true // its builder writes the notes, which this tool does not read
	}
	return c
}

func (w *world) cards() (out []seqsearch.Card) {
	for _, snap := range must(w.doc("x").Parent.Documents(w.base).GetAll()) {
		if snap.Data()["deleted"] != true && (w.builder == nil || snap.Data()["recording"] != true) {
			out = append(out, w.card(snap))
		}
	}
	return out
}

func (w *world) view() seqsearch.View {
	v := seqsearch.View{Cards: w.cards(), Uploads: map[seqsearch.Piece]seqsearch.UploadState{}}
	for p, handle := range w.handles {
		code, out := w.edge(http.MethodGet, sessionStatusPath+handle, "", nil)
		failed, _ := out["failed_segments"].(float64)
		total, _ := out["total_segments"].(float64)
		state, _ := out["status"].(string)
		v.Uploads[p] = seqsearch.UploadState{Missing: code == http.StatusNotFound, Failed: failed > 0, Shared: total > 1,
			Busy: code == http.StatusOK && !slices.Contains([]string{"completed", "failed", "partial_failure"}, state)}
	}
	return v
}

func (w *world) edit(e seqsearch.Event) {
	p := seqsearch.Piece{Rec: e.Rec, N: e.Piece}
	card, token := seqsearch.Card{}, ""
	for _, c := range w.cards() { // the one that shows the piece's words
		for _, t := range c.Tokens {
			if t == p.Token() || t == p.LiveToken() {
				card, token = c, t
			}
		}
	}
	if token == "" {
		return
	}
	w.edits++
	request := convwrite.Request{Action: "title", ID: card.ID, Text: fmt.Sprintf("My title %d", w.edits)}
	if e.Op == seqsearch.Speaker {
		request = convwrite.Request{Action: "speaker", ID: card.ID, IDs: []string{card.Lines[token]}, Kind: "person_id", Value: fmt.Sprintf("person-%d", w.edits)}
	}
	_, err := w.people.Execute(w.base, w.caller, request)
	w.note("edit", err)
	switch {
	case err != nil: // the person was told that it did not work
	case e.Op == seqsearch.Title:
		w.m.Titles[card.ID] = request.Text
	default:
		w.m.People[token] = request.Value
	}
}

func (w *world) apply(e seqsearch.Event) {
	piece := seqsearch.Piece{Rec: e.Rec, N: e.Piece}
	switch e.Op {
	case seqsearch.Upload:
		w.upload(piece, e.N, e.Arg)
	case seqsearch.Hear:
		w.hear[piece] = e.Arg
	case seqsearch.Close:
		w.close(e.Rec)
	case seqsearch.GPU:
		w.gpu()
	case seqsearch.Vendor:
		w.vendors()
	case seqsearch.Pass:
		w.pass(e.Arg)
	case seqsearch.Notes:
		w.notes(false)
	case seqsearch.Title, seqsearch.Speaker:
		w.edit(e)
	case seqsearch.Tick:
		w.clock(time.Now().Add(must(time.ParseDuration(e.Arg))))
	case seqsearch.Idle:
		w.settle(e.Arg)
	case seqsearch.Crash, seqsearch.Lose:
		w.faults.arm(e.Arg, e.N, e.Op == seqsearch.Crash)
	}
	w.m.Disturbed = w.m.Disturbed || w.faults.tookOne()
	if w.faults.isDead() || e.Op == seqsearch.Restart { // a new worker replaces it
		w.halt()
		w.start()
	}
}

var python = flag.String("seq.python", "", "backend's Python, to run the real card builder too")

var settings = flag.String("seq.env", "GO_BATCH_GPU_SECOND_TRANSCRIBER=on GO_BATCH_KEEP_STAGED_AUDIO=on", "extra worker settings, name=value")
