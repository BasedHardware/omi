package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const sharedManifest = `[
{"method":"GET","path":"/rows/{id}","unit":"rows","effect":"pure_read","mountable_in_mode":true},
{"method":"HEAD","path":"/rows/{id}","unit":"rows","effect":"pure_read","mountable_in_mode":true},
{"method":"PATCH","path":"/rows/{id}","unit":"rows","effect":"mutation","mountable_in_mode":true},
{"method":"POST","path":"/sealed/{id}","unit":"rows","effect":"mutation","mountable_in_mode":true},
{"method":"POST","path":"/files","unit":"rows","effect":"mutation","mountable_in_mode":true},
{"method":"DELETE","path":"/rows/{id}","unit":"rows","effect":"mutation","mountable_in_mode":false}]`

var sealer = crypt.New("apiddiff-test-secret-0123456789abcdef")

// app is a small service with the rules ports get wrong. Both servers run it on the same stores,
// and broken names the one rule the Go side misses.
type app struct {
	t          *testing.T
	docs       firestoreDocs
	redis      *redisx.Client
	switchedOn bool
	broken     string
}

// firestoreDocs is the part of the emulator client the app uses, through the proxy.
type firestoreDocs struct {
	get func(path string) map[string]any
	// commit stores all documents in one commit.
	commit func(docs map[string]map[string]any) error
}

func newDocs(t *testing.T, cfg docstore.Config) firestoreDocs {
	t.Helper()
	client := docstoretest.Raw(t, cfg)
	return firestoreDocs{
		get: func(path string) map[string]any {
			found, err := client.Doc(path).Get(context.Background())
			if status.Code(err) == codes.NotFound {
				return nil
			}
			if err != nil {
				t.Error(err)
				return nil
			}
			return found.Data()
		},
		commit: func(docs map[string]map[string]any) error {
			return docstoretest.SetAll(context.Background(), client, docs)
		},
	}
}

func (a app) blocked(owner string) bool {
	return a.broken != "no deletion check" && a.docs.get("account_deletions/"+owner) != nil
}

func (a app) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	owner := r.Header.Get("X-Owner")
	if a.blocked(owner) {
		a.answer(w, http.StatusForbidden, map[string]any{"detail": "deleting"})
		return
	}
	if !a.switchedOn && a.broken != "switch ignored" {
		a.answer(w, http.StatusNotFound, map[string]any{"detail": "off"})
		return
	}
	if global := a.docs.get("flags/rows"); global != nil && global["enabled"] == false && a.broken != "switch ignored" {
		a.answer(w, http.StatusNotFound, map[string]any{"detail": "off"})
		return
	}
	body, err := io.ReadAll(r.Body)
	if err != nil {
		a.t.Error(err)
	}
	title := ""
	switch {
	case r.Method == http.MethodGet || r.Method == http.MethodHead:
		a.read(w, owner, "users/"+owner+"/rows/"+filepath.Base(r.URL.Path))
		return
	case r.URL.Path == "/files":
		title, err = formTitle(r.Header.Get("Content-Type"), body)
	case strings.HasPrefix(r.URL.Path, "/sealed/"):
		var plain []byte
		plain, err = sealer.Open(owner, string(body))
		title = string(plain)
	default:
		var change struct {
			Title string `json:"title"`
		}
		err = json.Unmarshal(body, &change)
		title = change.Title
	}
	if err != nil || a.broken == "body dropped" {
		a.answer(w, http.StatusUnprocessableEntity, map[string]any{"detail": "body"})
		return
	}
	a.write(w, owner, filepath.Base(r.URL.Path), title)
}

func formTitle(media string, body []byte) (string, error) {
	r, err := http.NewRequestWithContext(context.Background(), http.MethodPost, "/", bytes.NewReader(body))
	if err != nil {
		return "", err
	}
	r.Header.Set("Content-Type", media)
	if err = r.ParseMultipartForm(1 << 20); err != nil {
		return "", err
	}
	file, header, err := r.FormFile("audio")
	if err != nil {
		return "", err
	}
	data, err := io.ReadAll(file)
	return fmt.Sprintf("%s %s %x", r.FormValue("name"), header.Filename, data), err
}

// refusal is the status a marked row answers with, or 0.
func (a app) refusal(row map[string]any) int {
	set := func(field string) bool {
		v, ok := row[field]
		return ok && v != false && a.broken != field+" ignored"
	}
	switch {
	case row == nil:
		return http.StatusNotFound
	case set("is_locked"):
		return http.StatusPaymentRequired
	case set("home_hidden_reason"), set("pre_pairing_quarantined"), set("sync_merged_into"),
		set("v3_owner_deleted"), set("deleted_spans"), set("send_blocked_spans"):
		return http.StatusNotFound
	}
	return 0
}

func (a app) read(w http.ResponseWriter, owner, path string) {
	row := a.docs.get(path)
	if a.broken != "deletion checked once" && a.blocked(owner) {
		a.answer(w, http.StatusForbidden, map[string]any{"detail": "deleting"})
		return
	}
	if code := a.refusal(row); code != 0 {
		a.answer(w, code, map[string]any{"detail": "refused"})
		return
	}
	a.readWrites(owner, path, row)
	a.answer(w, http.StatusOK, map[string]any{"title": row["title"]})
}

// readWrites is what a read stores: it expires an overdue row and counts the read in Redis. The
// answer shows neither.
func (a app) readWrites(owner, path string, row map[string]any) {
	if row["overdue"] == true && a.broken != "read write skipped" {
		next := maps.Clone(row)
		next["overdue"], next["state"] = false, "expired"
		if a.broken == "read write differs" {
			next["state"] = "resolved"
		}
		if err := a.docs.commit(map[string]map[string]any{path: next}); err != nil {
			a.t.Error(err)
		}
	}
	if a.redis != nil && a.broken != "read count skipped" {
		if _, err := a.redis.Do(a.t.Context(), "INCR", "reads:"+owner); err != nil {
			a.t.Error(err)
		}
	}
}

func (a app) write(w http.ResponseWriter, owner, id, title string) {
	rowPath, auditPath := "users/"+owner+"/rows/"+id, "users/"+owner+"/audits/"+id
	row := a.docs.get(rowPath)
	if code := a.refusal(row); code != 0 && row != nil {
		a.answer(w, code, map[string]any{"detail": "refused"})
		return
	}
	now := time.Now().UTC()
	next := map[string]any{"title": title, "updated_at": now}
	if a.broken == "stale timestamp" {
		next["updated_at"] = row["updated_at"]
	}
	audit := map[string]any{"title": title}
	if a.broken == "background write" {
		if err := a.docs.commit(map[string]map[string]any{"sweeps/last": {"ran": true}}); err != nil {
			a.t.Error(err)
		}
	}
	if a.broken == "wrong stored value" {
		audit["title"] = title + "!"
	}
	var err error
	if a.broken == "split write" {
		err = a.docs.commit(map[string]map[string]any{rowPath: next})
		if err == nil {
			err = a.docs.commit(map[string]map[string]any{auditPath: audit})
		}
	} else {
		err = a.docs.commit(map[string]map[string]any{rowPath: next, auditPath: audit})
	}
	if err != nil && a.broken != "failure acknowledged" {
		a.answer(w, http.StatusServiceUnavailable, map[string]any{"detail": "retry"})
		return
	}
	if a.redis != nil && a.broken != "cache kept" {
		if _, err = a.redis.Del(a.t.Context(), "rows:"+owner); err != nil {
			a.t.Error(err)
		}
	}
	a.answer(w, http.StatusOK, map[string]any{"title": title, "updated_at": now.Format("2006-01-02T15:04:05.000000Z")})
}

func (a app) answer(w http.ResponseWriter, code int, body map[string]any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if err := json.NewEncoder(w).Encode(body); err != nil {
		a.t.Error(err)
	}
}

// rig runs one case against a correct Python side and a Go side with one broken rule.
type rig struct {
	broken    string
	on        bool
	redis     *redisx.Client
	redisAddr string
	ignore    string
	files     map[string]string // extra flag name to file content
	flags     []string
	manifest  string // sharedManifest when empty
	output    *bytes.Buffer
}

// emulatorHost is the emulator's address. TestMain hides the variable from clients, which would
// otherwise dial the emulator past the proxy.
var emulatorHost string

func TestMain(m *testing.M) {
	emulatorHost = os.Getenv(docstoretest.HostEnv)
	if err := os.Unsetenv(docstoretest.HostEnv); err != nil {
		panic(err)
	}
	os.Exit(m.Run())
}

func requireEmulator(t *testing.T) {
	t.Helper()
	if emulatorHost != "" {
		return
	}
	if os.Getenv(docstoretest.RequiredEnv) == "1" {
		t.Fatal("no Firestore emulator: this run must not skip Firestore tests")
	}
	t.Skip("no Firestore emulator: run through scripts/with-firestore.sh (make check)")
}

func (g rig) run(t *testing.T, cases string, want int) apiddiff.Report {
	t.Helper()
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		t.Fatal(err)
	}
	project, proxy := "demo-"+hex.EncodeToString(suffix), freeAddress(t)
	docs := newDocs(t, docstore.Config{Project: project, Emulator: proxy})
	python := httptest.NewServer(app{t: t, docs: docs, redis: g.redis, switchedOn: g.on})
	t.Cleanup(python.Close)
	goSide := httptest.NewServer(app{t: t, docs: docs, redis: g.redis, switchedOn: g.on, broken: g.broken})
	t.Cleanup(goSide.Close)
	dir := t.TempDir()
	args := []string{"--shared-state", "--python-base", python.URL, "--go-base", goSide.URL, "--settle", "40ms",
		"--firestore-emulator", emulatorHost, "--firestore-proxy", proxy, "--firestore-project", project}
	if g.redisAddr != "" {
		args = append(args, "--redis", g.redisAddr)
	}
	if g.ignore != "" {
		args = append(args, "--ignore-documents", g.ignore)
	}
	args = append(args, g.flags...)
	out := filepath.Join(dir, "report")
	args = append(args, "--json-out", out)
	files := map[string]string{"cases": cases}
	maps.Copy(files, g.files)
	for name, content := range files {
		file := filepath.Join(dir, name)
		if err := os.WriteFile(file, []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
		args = append(args, "--"+name, file)
	}
	var stdout, stderr bytes.Buffer
	if got := run(t.Context(), args, strings.NewReader(cmp.Or(g.manifest, sharedManifest)), &stdout, &stderr); got != want {
		report, err := os.ReadFile(out)
		t.Fatalf("exit %d want %d: %s%s%s %v", got, want, &stdout, &stderr, report, err)
	}
	if g.output != nil {
		g.output.Write(stdout.Bytes())
	}
	var r apiddiff.Report
	if want == 2 {
		t.Log(stderr.String())
		return r
	}
	if err := readJSON(out, &r); err != nil {
		t.Fatal(err)
	}
	return r
}

func freeAddress(t *testing.T) string {
	t.Helper()
	l, err := new(net.ListenConfig).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := l.Addr().String()
	if err = l.Close(); err != nil {
		t.Fatal(err)
	}
	return address
}
