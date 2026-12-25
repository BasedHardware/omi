//go:build seqsearch

// Package main drives the real session worker with generated event sequences. run.sh
// overlays these files on cmd/workerd as test files, so no product file changes.
package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/tools/seqsearch"
)

const (
	uid     = "synthetic-owner"
	secret  = "0123456789abcdef0123456789abcdef"
	project = "demo-seqsearch"
	// captureBase is when the first recording starts; a sequence begins nine hours later.
	captureBase = 1_800_000_000
)

var begin = time.Unix(captureBase, 0).Add(9 * time.Hour)

type world struct {
	t       *testing.T
	trace   bool
	base    context.Context
	env     map[string]string
	admin   *pgxpool.Pool
	wipe    string // empties every table that a migration left empty
	project string
	host    string   // the real emulator
	server  *url.URL // the real database
	raw     *firestore.Client
	people  convwritestore.Store
	caller  apix.Call
	codec   crypt.Codec
	net     *fakeNet
	serial  atomic.Int64

	// One worker's life.
	rt     *sessionRuntime
	q      *queue.Store
	ctx    context.Context
	stop   context.CancelFunc
	faults *faults
	shut   func() error
	unplug func() // closes the proxies

	// One sequence.
	m       *seqsearch.Model
	hear    map[[2]int]string
	reports []report
	noted   map[string]map[string]struct{}
	runs    map[string]int
	begun   map[int]bool
	closed  map[int]bool
	routes  map[[2]int]string // every piece the phone ever tried to send
	handles map[[2]int]string // what the phone polls for a piece
	edits   int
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
	t.Setenv("no_proxy", "127.0.0.1,localhost")
	for _, outside := range []string{"firestore.googleapis.com", "storage.googleapis.com"} {
		to := must(http.ProxyFromEnvironment(httptest.NewRequest(http.MethodGet, "https://"+outside, nil)))
		if to == nil || to.Host != "127.0.0.1:1" {
			t.Fatalf("%s is still reachable", outside)
		}
	}
	for _, name := range []string{"TEST_DATABASE_URL", docstoretest.HostEnv} {
		if !strings.Contains(os.Getenv(name), "127.0.0.1") && !strings.Contains(os.Getenv(name), "localhost") {
			t.Fatalf("%s must name this machine", name)
		}
	}
}

func openWorld(t *testing.T) *world {
	sealOff(t)
	ctx := context.Background()
	w := &world{t: t, base: ctx, project: fmt.Sprintf("%s-%d", project, os.Getpid()), codec: crypt.New(secret),
		host: os.Getenv(docstoretest.HostEnv)}
	w.net = &fakeNet{dead: func() bool { return w.faults.isDead() }, hear: func(piece [2]int) string {
		w.m.Sent(piece[0], piece[1], true)
		how := w.behavior(piece)
		w.m.Answered(piece[0], piece[1], how, false)
		return how
	}}

	// A database of its own whose now() and clock_timestamp() read the virtual clock.
	server := must(url.Parse(os.Getenv("TEST_DATABASE_URL")))
	name := fmt.Sprintf("seqsearch_%d", os.Getpid())
	root := must(pgx.Connect(ctx, server.String()))
	must(root.Exec(ctx, "CREATE DATABASE "+name))
	t.Cleanup(func() {
		root.Exec(ctx, "DROP DATABASE "+name+" WITH (FORCE)")
		root.Close(ctx)
	})
	server.Path = "/" + name
	setup := must(pgx.Connect(ctx, server.String()))
	must(setup.Exec(ctx, virtualSQL("clock_timestamp", "VOLATILE")+virtualSQL("statement_timestamp", "STABLE")+
		virtualSQL("transaction_timestamp", "STABLE")+virtualSQL("now", "STABLE")+
		"ALTER DATABASE "+name+" SET search_path=public,pg_catalog;ALTER DATABASE "+name+" SET jit=off"))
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
	w.env = map[string]string{
		"FIRESTORE_PROJECT": w.project, "ENCRYPTION_SECRET": secret,
		"GO_BATCH_SESSION_EDGE_KEY": secret, "GO_BATCH_SESSION_BUCKET": "synthetic",
		"GO_BATCH_SESSION_NAMESPACE": "batch_pipeline_seqsearch", "GO_BATCH_COMPUTE_AUDIENCE": "https://example.com",
		"GO_BATCH_COMPUTE_SUBJECT": "1", "MODULATE_API_KEY": "synthetic", "SONIOX_API_KEY": "synthetic",
		"GO_BATCH_SESSION_NATIVE_RECORD": "on", "GO_BATCH_SAVE_SESSION_AUDIO": "off",
		"GO_BATCH_SESSION_SUMMARY_QUEUE":   "projects/p/locations/l/queues/q",
		"GO_BATCH_SESSION_SUMMARY_HANDLER": "https://example.com/v2/enrichment/run",
		"GO_BATCH_SESSION_SUMMARY_INVOKER": "tasks@example.iam.gserviceaccount.com",
	}
	w.server = server
	for _, setting := range strings.Fields(*settings) {
		k, v, _ := strings.Cut(setting, "=")
		w.env[k] = v
	}
	w.m = seqsearch.NewModel()
	w.openQueue(nil)
	if err := errors.Join(w.q.Migrate(w.ctx), migrateSession(w.ctx, server.String())); err != nil {
		t.Fatal(err)
	}
	w.q.Close()
	w.unplug()
	w.wipe = w.wiper()
	return w
}

func virtualSQL(name, volatility string) string {
	return `CREATE TABLE IF NOT EXISTS public.seq_clock(origin timestamptz, virtual timestamptz);
CREATE FUNCTION public.` + name + `() RETURNS timestamptz LANGUAGE sql ` + volatility + ` AS $$
 SELECT COALESCE((SELECT virtual+(pg_catalog.` + name + `()-origin)/` + fmt.Sprint(time.SeqRate) + ` FROM public.seq_clock),pg_catalog.` + name + `()) $$;`
}

func (w *world) wiper() string {
	rows := must(w.admin.Query(w.base, "SELECT tablename::text FROM pg_catalog.pg_tables WHERE schemaname='public' AND tablename<>'seq_clock' ORDER BY 1"))
	var empty []string
	for _, table := range must(pgx.CollectRows(rows, pgx.RowTo[string])) {
		var used bool
		if err := w.admin.QueryRow(w.base, "SELECT EXISTS(SELECT 1 FROM "+table+")").Scan(&used); err != nil {
			w.t.Fatal(err)
		}
		if !used {
			empty = append(empty, table)
		}
	}
	return "TRUNCATE " + strings.Join(empty, ",") + " RESTART IDENTITY"
}

func (w *world) config() config {
	return must(readConfig(func(k string) (string, bool) { v, ok := w.env[k]; return v, ok }, false))
}

// openQueue plugs a new worker in behind new faults. A fault that was armed for the last
// worker and did not fire yet waits for this one.
func (w *world) openQueue(last *faults) config {
	w.faults = &faults{conns: map[net.Conn]struct{}{}}
	if last != nil {
		w.faults.armed, w.faults.left, w.faults.kill = last.armed, last.left, last.kill
	}
	postgres, firestore, unplug := plugIn(w.faults, w.server.Host, w.host)
	proxied := *w.server
	proxied.Host = postgres
	w.env["DATABASE_URL"], w.env["emulator"], w.unplug = proxied.String(), firestore, unplug
	os.Setenv(docstoretest.HostEnv, firestore)

	cfg := w.config()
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
	release := func() {
		shut()
		rt.close()
		q.Close()
		unplug()
	}
	w.rt = nil
	if w.faults.isDead() {
		go release() // a call that a dead worker left behind may hold a connection for minutes
	} else {
		release()
	}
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
	w.m, w.hear, w.reports = seqsearch.NewModel(), map[[2]int]string{}, nil
	w.noted, w.runs = map[string]map[string]struct{}{}, map[string]int{}
	w.begun, w.closed, w.routes = map[int]bool{}, map[int]bool{}, map[[2]int]string{}
	w.handles, w.edits = map[[2]int]string{}, 0
	w.serial.Store(0)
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

func (w *world) behavior(piece [2]int) string {
	how := cmp.Or(w.hear[piece], seqsearch.HearWords)
	if how != seqsearch.HearBroken {
		delete(w.hear, piece)
	}
	return how
}

func captureAt(rec, piece int) float64 {
	return captureBase + float64(seqsearch.Recordings[rec].Start+seqsearch.Offset(rec, piece))
}

func pieceAt(at float64) (key [2]int, ok bool) {
	for rec := range seqsearch.Recordings {
		for piece := range seqsearch.Pieces {
			if captureAt(rec, piece) == at {
				return [2]int{rec, piece}, true
			}
		}
	}
	return key, false
}

func ends(rec int) float64 { return captureAt(rec, seqsearch.Pieces-1) + seqsearch.PieceSeconds }

func liveID(rec int) string { return fmt.Sprintf("streamed-%d", rec) }

// stream is the voice service: it writes the live conversation with provisional words.
func (w *world) stream(rec int) {
	if seqsearch.Recordings[rec].Lane == seqsearch.Phone || w.begun[rec] {
		return
	}
	w.begun[rec] = true
	start := time.Unix(int64(captureAt(rec, 0)), 0).UTC()
	var lines []any
	for piece := range seqsearch.Pieces {
		at := float64(seqsearch.Offset(rec, piece))
		lines = append(lines, map[string]any{"id": fmt.Sprintf("line-%d-%d", rec, piece), "text": seqsearch.LiveToken(rec, piece),
			"start": at + 0.7, "end": at + 2.2, "speaker": "SPEAKER_00", "speaker_id": int64(0), "is_user": false, "person_id": nil})
	}
	doc := map[string]any{"id": liveID(rec), "uid": uid, "status": "in_progress", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": time.Unix(int64(ends(rec)), 0).UTC(), "source": "omi", "language": "en",
		"client_device_id": seqsearch.Recordings[rec].Device, "sync_content_revision": int64(1), "transcript_segments": lines, "structured": map[string]any{"title": "", "overview": ""}}
	if seqsearch.Recordings[rec].Lane == seqsearch.Live {
		doc["recording"] = true
	}
	must(w.doc(liveID(rec)).Set(w.base, doc))
	w.m.Streamed(rec)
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
		for piece := range seqsearch.Pieces {
			if w.m.IsAccepted(rec, piece) {
				w.upload(rec, piece, 1, w.routes[[2]int{rec, piece}])
			}
		}
	}
}

func (w *world) upload(rec, first, n int, route string) {
	recording := seqsearch.Recordings[rec]
	w.stream(rec)
	if recording.Lane == seqsearch.Native {
		n = 1
	}
	var chunks, keys []any
	last := min(first+max(n, 1), seqsearch.Pieces)
	for piece := first; piece < last; piece++ {
		k := [2]int{rec, piece}
		// A sender keeps its choice when it repeats a piece.
		w.routes[k] = cmp.Or(w.routes[k], route)
		meta := map[string]any{"engine_epoch": 1, "source": "omi", "language": "en", "client_device_id": recording.Device, "fresh": recording.Lane != seqsearch.Phone}
		if recording.Lane == seqsearch.Native {
			meta["conversation_id"] = liveID(rec)
		}
		if w.routes[k] != "gpu" && !seqsearch.Silent(rec, piece) {
			meta["vendor_spans"] = []any{map[string]any{"start": 0.5, "end": 2.5}}
		}
		way := w.routes[k]
		if seqsearch.Silent(rec, piece) {
			way = "gpu"
		}
		chunks = append(chunks, map[string]any{"wav": pieceWAV(rec, piece), "capture_at": captureAt(rec, piece), "route": way, "meta": meta})
		keys = append(keys, string(session.Key(uid, captureAt(rec, piece), sha256.Sum256(pieceWAV(rec, piece)))))
	}
	body := map[string]any{"version": 1, "total_files": 1, "lane": "fresh", "chunk_keys": keys, "chunks": chunks}
	if recording.Lane == seqsearch.Native {
		body["kind"] = "native_record"
		body["record_ranges"] = []any{map[string]any{"start": captureAt(rec, 0), "end": ends(rec), "revision": 1}}
		if w.closed[rec] {
			body["finish"] = map[string]any{"job_id": "seal", "revision": 1, "upload_revision": 1, "sealed_at": ends(rec)}
		}
	}
	code, out := w.edge(http.MethodPost, sessionAdmissionPath, ":platform", body)
	if code == http.StatusOK {
		for piece := first; piece < last; piece++ {
			w.m.Accepted(rec, piece)
			w.handles[[2]int{rec, piece}] = out["upload_id"].(string)
		}
	} else if code < 500 {
		w.t.Fatalf("the worker refused recording %d piece %d with %d", rec, first, code)
	}
}

// edge calls the worker as the signed front end does.
func (w *world) edge(method, path, funding string, body any) (int, map[string]any) {
	raw, _ := json.Marshal(body)
	claim := base64.RawURLEncoding.EncodeToString([]byte(uid)) + fmt.Sprintf(":%d", time.Now().Unix()+50) + funding
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(method + "\n" + path + "\n" + claim))
	r := httptest.NewRequestWithContext(w.ctx, method, path, bytes.NewReader(raw))
	r.Header.Set("X-Omi-Session-Owner", claim+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
	// The front end's own decision that this owner's plan pays for the audio.
	funded := "funded:" + time.Now().UTC().Format("2006-01")
	mac = hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte("allowance\n" + method + "\n" + path + "\n" + claim + "\n" + funded))
	r.Header.Set(sessionAllowanceHeader, funded+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
	return w.call(w.rt.handler, r)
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
	switch name {
	case "publish":
		w.note(name, w.rt.publish(w.ctx))
	case "summary":
		w.note(name, w.rt.summarize(w.ctx))
	case "promote":
		w.note("seed", w.rt.retentionPass(w.ctx))
		w.note(name, w.rt.promote(w.ctx))
	case "expire":
		w.note(name, w.rt.expireCompute(w.ctx))
	case "reopen":
		w.note(name, w.rt.store.ReopenHidden(w.ctx))
	}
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
	woken := map[string]bool{}
	for _, t := range w.net.tasks {
		if t.kind == "sync_reprocess" {
			woken[t.key] = true
		}
	}
	w.net.tasks = nil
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
		card := w.card(snap)
		saw := map[string]struct{}{}
		for rec := range seqsearch.Recordings {
			for piece := range seqsearch.Pieces {
				if token := seqsearch.Token(rec, piece); card.Has(token) > 0 {
					saw[token] = struct{}{}
				}
			}
		}
		w.noted[id] = saw
		w.runs[id]++
		patch := map[string]any{"summary_output_present": true, "structured": map[string]any{"overview": "Synthetic notes."}}
		if user, _ := snap.Data()["user_title"].(string); user == "" {
			patch["structured"].(map[string]any)["title"] = "Synthetic title"
		}
		must(snap.Ref.Set(w.base, patch, firestore.MergeAll))
		must(request.Ref.Set(w.base, map[string]any{"dormant": true, "summary_seen": true, "due_at": nil, "dispatch": nil}, firestore.MergeAll))
	}
}

func (w *world) card(snap *firestore.DocumentSnapshot) seqsearch.Card {
	doc := snap.Data()
	c := seqsearch.Card{ID: snap.Ref.ID, People: map[string]string{}, Noted: w.noted[snap.Ref.ID], NoteRuns: w.runs[snap.Ref.ID]}
	notes, _ := doc["structured"].(map[string]any)
	c.Title, _ = notes["title"].(string)
	c.Busy = doc["status"] == "processing" || doc["status"] == "in_progress"
	for _, line := range w.lines(doc) {
		text, _ := line["text"].(string)
		c.Text += strings.ToLower(text) + "\n"
		person, _ := line["person_id"].(string)
		for _, token := range strings.Fields(strings.ToLower(text)) {
			c.People[token] = person
		}
	}
	return c
}

func (w *world) lines(doc map[string]any) (out []map[string]any) {
	stored := doc["transcript_segments"]
	if raw, ok := stored.([]byte); ok {
		stored = map[string]any{"base64": base64.StdEncoding.EncodeToString(raw)}
	}
	raw := must(json.Marshal(stored))
	for _, line := range must(w.codec.Decode(uid, crypt.Transcript{Segments: raw, Compressed: doc["transcript_segments_compressed"] == true})) {
		var v map[string]any
		json.Unmarshal(line, &v)
		out = append(out, v)
	}
	return out
}

func (w *world) view() seqsearch.View {
	v := seqsearch.View{Uploads: map[[2]int]seqsearch.UploadState{}}
	for _, snap := range must(w.doc("x").Parent.Documents(w.base).GetAll()) {
		if snap.Data()["deleted"] != true {
			v.Cards = append(v.Cards, w.card(snap))
		}
	}
	for rec := range seqsearch.Recordings {
		for piece := range seqsearch.Pieces {
			if !w.m.IsAccepted(rec, piece) {
				continue
			}
			code, out := w.edge(http.MethodGet, sessionStatusPath+w.handles[[2]int{rec, piece}], "", nil)
			failed, _ := out["failed_segments"].(float64)
			total, _ := out["total_segments"].(float64)
			state, _ := out["status"].(string)
			v.Uploads[[2]int{rec, piece}] = seqsearch.UploadState{Missing: code == http.StatusNotFound, Failed: failed > 0, Shared: total > 1,
				Busy: code == http.StatusOK && !slices.Contains([]string{"completed", "failed", "partial_failure"}, state)}
		}
	}
	return v
}

// find returns the open card that shows a piece's words, and the line they are in.
func (w *world) find(rec, piece int) (id, line, token string) {
	for _, snap := range must(w.doc("x").Parent.Documents(w.base).GetAll()) {
		if snap.Data()["deleted"] == true {
			continue
		}
		for _, l := range w.lines(snap.Data()) {
			text, _ := l["text"].(string)
			for _, want := range []string{seqsearch.Token(rec, piece), seqsearch.LiveToken(rec, piece)} {
				if strings.Contains(strings.ToLower(text), want) {
					line, _ = l["id"].(string)
					return snap.Ref.ID, line, want
				}
			}
		}
	}
	return "", "", ""
}

func (w *world) edit(e seqsearch.Event) {
	id, line, token := w.find(e.Rec, e.Piece)
	if id == "" {
		return
	}
	w.edits++
	request := convwrite.Request{Action: "title", ID: id, Text: fmt.Sprintf("My title %d", w.edits)}
	if e.Op == seqsearch.Speaker {
		request = convwrite.Request{Action: "speaker", ID: id, IDs: []string{line}, Kind: "person_id", Value: fmt.Sprintf("person-%d", w.edits)}
	}
	_, err := w.people.Execute(w.base, w.caller, request)
	w.note("edit", err)
	if err != nil {
		return // the person was told that it did not work
	}
	if e.Op == seqsearch.Title {
		w.m.Titled(id, request.Text)
	} else {
		w.m.Named(token, request.Value)
	}
}

func (w *world) apply(e seqsearch.Event) {
	switch e.Op {
	case seqsearch.Upload:
		w.upload(e.Rec, e.Piece, e.N, e.Arg)
	case seqsearch.Hear:
		w.hear[[2]int{e.Rec, e.Piece}] = e.Arg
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
	case seqsearch.Restart:
		w.halt()
		w.start()
	case seqsearch.Crash, seqsearch.Lose:
		w.faults.arm(e.Arg, e.N, e.Op == seqsearch.Crash)
	}
	w.recover()
}

// recover replaces a worker that died in the last step.
func (w *world) recover() {
	fired, died := w.faults.outcome()
	if fired {
		w.m.Disturbed()
	}
	if died {
		w.halt()
		w.start()
	}
}

var settings = flag.String("seq.env", "GO_BATCH_GPU_SECOND_TRANSCRIBER=on GO_BATCH_KEEP_STAGED_AUDIO=on", "extra worker settings, name=value")
