package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/encoding/protowire"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	seededRow = `"users/u1/rows/r1":{"fields":{"title":{"stringValue":"old"},"updated_at":{"timestampValue":"2026-01-02T03:04:05Z"},
		"started_at":{"timestampValue":"2026-01-02T03:00:00Z"},"finished_at":{"timestampValue":"2026-01-02T03:04:00Z"}}}`
	readRow  = `"method":"GET","path":"/rows/r1","headers":{"X-Owner":"u1"}`
	patchRow = `"method":"PATCH","path":"/rows/r1","headers":{"X-Owner":"u1"},"body":{"json":{"title":"new"}}`
	bothDocs = `"atomic":["users/u1/rows/r1","users/u1/audits/*"]`
)

func state(extra string) string {
	return `"state":{"owner":"u1","firestore":{` + seededRow + `}` + extra + `}`
}

// TestSharedState runs each class twice: a correct Go side matches, and one with the named
// rule broken is reported for that reason.
func TestSharedState(t *testing.T) {
	t.Parallel()
	requireEmulator(t)
	sealed, err := sealer.SealWithNonce("u1", []byte("sealed title"), make([]byte, 12))
	if err != nil {
		t.Fatal(err)
	}
	envelope := base64.StdEncoding.EncodeToString([]byte(sealed))
	marker := func(profile, name string) string {
		return `{` + readRow + `,` + state(`,"profile":"`+profile+`","document":"users/u1/rows/r1","marker":"`+name+`"`) + `,"python_status":404}`
	}
	for _, tc := range []struct {
		name, cases, broken string
		off                 bool
		files               map[string]string
		want                []string
	}{
		{name: "deleting_account", broken: "no deletion check", cases: `{` + patchRow + `,` + state(`,"profile":"deleting_account"`) + `,"python_status":403}`,
			want: []string{"status", "state/firestore/users~1u1~1rows~1r1/fields/title/stringValue: string value", "state/firestore/users~1u1~1audits~1r1: missing vs object"}},
		{name: "deletion after admission", broken: "deletion checked once", cases: `{` + readRow + `,` + state(`,"profile":"deleting_account","after_admission":true`) + `,"python_status":403}`,
			want: []string{"deletion: go answered 200 after the marker landed"}},
		{name: "marker never read", broken: "no deletion check", cases: `{` + readRow + `,` + state(`,"profile":"deleting_account","after_admission":true`) + `,"python_status":403}`,
			want: []string{"deletion: go never read the marker"}},
		{name: "locked_row read", broken: "is_locked ignored", cases: `{` + readRow + `,` + state(`,"profile":"locked_row","document":"users/u1/rows/r1"`) + `,"python_status":402}`,
			want: []string{"status", "/title: missing vs string"}},
		{name: "locked_row write", broken: "is_locked ignored", cases: `{` + patchRow + `,` + state(`,"profile":"locked_row","document":"users/u1/rows/r1"`) + `,"python_status":402}`,
			want: []string{"state/firestore/users~1u1~1rows~1r1/fields/is_locked: object vs missing"}},
		{name: "home_hidden_reason", broken: "home_hidden_reason ignored", cases: marker("hidden_row", "home_hidden_reason"), want: []string{"status"}},
		{name: "pre_pairing_quarantined", broken: "pre_pairing_quarantined ignored", cases: marker("hidden_row", "pre_pairing_quarantined"), want: []string{"status"}},
		{name: "sync_merged_into", broken: "sync_merged_into ignored", cases: marker("merged_row", "sync_merged_into"), want: []string{"status"}},
		{name: "deleted_spans", broken: "deleted_spans ignored", cases: marker("merged_row", "deleted_spans"), want: []string{"status"}},
		{name: "send_blocked_spans", broken: "send_blocked_spans ignored", cases: marker("merged_row", "send_blocked_spans"), want: []string{"status"}},
		{name: "v3_owner_deleted", broken: "v3_owner_deleted ignored", cases: marker("merged_row", "v3_owner_deleted"), want: []string{"status"}},
		{name: "env kill switch", broken: "switch ignored", off: true, files: map[string]string{"server-env": `{"ROWS_ENABLED":"false"}`},
			cases: `{` + readRow + `,` + state(`,"profile":"kill_switch_off","switch":{"env":"ROWS_ENABLED","off":"false"}`) + `,"python_status":404}`, want: []string{"status"}},
		{name: "document kill switch", broken: "switch ignored", files: map[string]string{"baseline": `{"flags/rows":{"fields":{"enabled":{"booleanValue":true}}}}`},
			cases: `{` + readRow + `,` + state(`,"profile":"kill_switch_off","switch":{"document":"flags/rows","field":"enabled","off":{"booleanValue":false}}`) + `,"python_status":404}`, want: []string{"status"}},
		{name: "encrypted envelope", broken: "body dropped", cases: `{"method":"POST","path":"/sealed/r1","headers":{"X-Owner":"u1"},"body":{"base64":"` + envelope + `"},` + state("") + `,"python_status":200}`,
			want: []string{"status", "/title: string vs missing"}},
		{name: "multipart", broken: "body dropped", cases: `{"method":"POST","path":"/files","headers":{"X-Owner":"u1"},"body":{"multipart":[{"name":"name","value":"a"},{"name":"audio","filename":"a.bin","base64":"AP8="}]},` + state("") + `,"python_status":200}`,
			want: []string{"status"}},
		{name: "stored value", broken: "wrong stored value", cases: `{` + patchRow + `,` + state("") + `,"python_status":200}`,
			want: []string{"state/firestore/users~1u1~1audits~1r1/fields/title/stringValue: string value"}},
		{name: "stale timestamp", broken: "stale timestamp", cases: `{` + patchRow + `,` + state("") + `,"python_status":200}`,
			want: []string{"state/firestore/users~1u1~1rows~1r1/fields/updated_at/timestampValue: string value"}},
		{name: "split write", broken: "split write", cases: `{` + patchRow + `,` + state("") + `,` + bothDocs + `,"python_status":200}`,
			want: []string{"atomic: 1 vs 2 commits", "atomic/precondition/2: partial state/firestore/users~1u1~1rows~1r1/fields/title/stringValue: string value"}},
		{name: "lost write", broken: "failure acknowledged", cases: `{` + patchRow + `,` + state("") + `,` + bothDocs + `,"python_status":200}`,
			want: []string{"atomic/precondition/1: go answered 200 and lost the write"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if r := (rig{on: !tc.off, files: tc.files}).run(t, tc.cases, 0); r.Failed != 0 || r.Results[0].Differences != nil {
				t.Fatal(r.Results)
			}
			r := rig{on: !tc.off, files: tc.files, broken: tc.broken}.run(t, tc.cases, 1)
			got := strings.Join(r.Results[0].Differences, "\n")
			for _, want := range tc.want {
				if !strings.Contains(got, want) {
					t.Errorf("missing %q in:\n%s", want, got)
				}
			}
		})
	}
}

// A case that never reaches the behavior it names must not pass because both sides agree.
func TestSharedStateIsNotVacuous(t *testing.T) {
	requireEmulator(t)
	r := rig{on: true}.run(t, `{`+readRow+`,`+state("")+`,"python_status":404}`, 1)
	if got := r.Results[0].Differences; len(got) != 1 || got[0] != "python_status: want 404, got 200" {
		t.Fatal(got)
	}
	r = rig{on: true}.run(t, `{`+readRow+`,`+state("")+`,`+bothDocs+`,"python_status":200}`, 1)
	if got := r.Results[0].Differences; len(got) != 1 || got[0] != "atomic: go committed none of these documents" {
		t.Fatal(got)
	}
}

func TestSharedStateIgnoresNamedBackgroundDocuments(t *testing.T) {
	requireEmulator(t)
	cases := `{` + patchRow + `,` + state("") + `,"python_status":200}`
	r := rig{on: true, broken: "background write"}.run(t, cases, 1)
	if got := r.Results[0].Differences; len(got) != 1 || got[0] != "state/firestore/sweeps~1last: missing vs object" {
		t.Fatal(got)
	}
	rig{on: true, broken: "background write", ignore: "sweeps/*"}.run(t, cases, 0)
}

func TestSharedStateRefusesUsedProject(t *testing.T) {
	requireEmulator(t)
	s := stores{client: localClient(10 * time.Second), base: "http://" + emulatorHost, project: redistest.Unique(t, "demo-used-"), ignored: []string{"keep/*"}}
	if err := s.write(t.Context(), apiddiff.Documents{"keep/me": {}}); err != nil {
		t.Fatal(err)
	}
	listener := proxyListener(t)
	_, err := new(runner).open(t.Context(), sharedConfig{
		emulator: emulatorHost, proxy: listener.Addr().String(), listener: listener,
		project: s.project, ignore: "keep/*",
	}, nil)
	if err == nil || !strings.Contains(err.Error(), "not empty") {
		t.Fatal(err)
	}
	s.ignored = nil
	if left, err := s.snapshot(t.Context(), nil); err != nil || len(left.Firestore) != 1 {
		t.Fatal("the document was erased", left, err)
	}
}

// Firestore answers a marker read with a message, a NOT_FOUND status or an empty stream.
func TestMarkerLandsOnEveryAnswer(t *testing.T) {
	requireEmulator(t)
	name := "projects/demo-marker/databases/(default)/documents/account_deletions/u1"
	for _, method := range []string{"BatchGetDocuments", "GetDocument"} {
		t.Run(method, func(t *testing.T) {
			listener := proxyListener(t)
			address := listener.Addr().String()
			p, err := startProxy(listener, emulatorHost)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if closeErr := p.Close(); closeErr != nil {
					t.Error(closeErr)
				}
			}()
			p.arm(plan{marker: "account_deletions/u1", land: func(context.Context) error { return nil }})
			conn, err := grpc.NewClient(address, grpc.WithTransportCredentials(insecure.NewCredentials()))
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if closeErr := conn.Close(); closeErr != nil {
					t.Error(closeErr)
				}
			}()
			// GetDocument names the document in field 1, BatchGetDocuments the database there and
			// the documents in field 2.
			request := protowire.AppendString(protowire.AppendTag(nil, 1, protowire.BytesType), name)
			if method == "BatchGetDocuments" {
				request = protowire.AppendString(protowire.AppendTag(nil, 1, protowire.BytesType), "projects/demo-marker/databases/(default)")
				request = protowire.AppendString(protowire.AppendTag(request, 2, protowire.BytesType), name)
			}
			stream, err := conn.NewStream(t.Context(), &grpc.StreamDesc{ServerStreams: true}, "/google.firestore.v1.Firestore/"+method, grpc.ForceCodecV2(frames{}))
			if err != nil {
				t.Fatal(err)
			}
			if err = errors.Join(stream.SendMsg(&request), stream.CloseSend()); err != nil {
				t.Fatal(err)
			}
			var reply []byte
			err = stream.RecvMsg(&reply)
			if method == "GetDocument" && status.Code(err) != codes.NotFound || method != "GetDocument" && err != nil {
				t.Fatal(err)
			}
			if _, landed, recordErr := p.record(); !landed || recordErr != nil {
				t.Fatal("the marker did not land", recordErr)
			}
		})
	}
}

// TestSharedStateRedis needs a server of its own, because the harness erases the database.
func TestSharedStateRedis(t *testing.T) {
	address := privateRedis(t)
	client, err := redisx.New(redisx.Config{Addr: address})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	t.Setenv("REDIS_DB_PASSWORD", "")
	requireEmulator(t)
	cases := `{` + patchRow + `,` + state(`,"redis":{"rows:u1":"cached"},"redis_observe":["rows:u1"]`) + `,"python_status":200}`
	for broken, want := range map[string]int{"": 0, "cache kept": 1} {
		if _, err = client.Do(t.Context(), "FLUSHDB"); err != nil {
			t.Fatal(err)
		}
		r := rig{on: true, redis: client, redisAddr: address, broken: broken}.run(t, cases, want)
		if got := strings.Join(r.Results[0].Differences, ","); want == 1 && !strings.Contains(got, `state/redis/rows:u1/type: string value`) {
			t.Fatal(got)
		}
	}
	// The last run left a key behind.
	rig{on: true, redis: client, redisAddr: address}.run(t, cases, 2)
}

func TestObserveRedisTypes(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	prefix := redistest.Unique(t, "apiddiff-")
	s := stores{redis: client}
	for _, tc := range []struct {
		command []string
		want    string
	}{
		{[]string{"SET", "string", "v", "EX", "100"}, `{"ttl":100,"type":"string","value":"v"}`},
		{[]string{"SADD", "set", "b", "a"}, `{"ttl":-1,"type":"set","value":["a","b"]}`},
		{[]string{"HSET", "hash", "f", "1"}, `{"ttl":-1,"type":"hash","value":{"f":"1"}}`},
		{[]string{"RPUSH", "list", "b", "a"}, `{"ttl":-1,"type":"list","value":["b","a"]}`},
		{[]string{"ZADD", "zset", "2", "a"}, `{"ttl":-1,"type":"zset","value":["a","2"]}`},
		{[]string{"DEL", "absent"}, `{"type":"none"}`},
	} {
		key := prefix + tc.command[1]
		tc.command[1] = key
		if _, err := client.Do(t.Context(), tc.command...); err != nil {
			t.Fatal(err)
		}
		value, err := s.observe(t.Context(), key)
		if err != nil {
			t.Fatal(err)
		}
		got, err := json.Marshal(value)
		if err != nil || string(got) != tc.want && string(got) != strings.Replace(tc.want, "100", "99", 1) {
			t.Errorf("%s: %s %v", tc.command[0], got, err)
		}
		if _, err = client.Del(t.Context(), key); err != nil {
			t.Error(err)
		}
	}
}

func privateRedis(t *testing.T) string {
	t.Helper()
	program, err := exec.LookPath("redis-server")
	if err != nil {
		t.Skip("no redis-server on PATH to start a private server (TestObserveRedisTypes runs on the shared one)")
	}
	address := freeAddress(t)
	_, port, err := net.SplitHostPort(address)
	if err != nil {
		t.Fatal(err)
	}
	server := exec.CommandContext(t.Context(), program, "--bind", "127.0.0.1", "--port", port, "--save", "", "--appendonly", "no", "--dir", t.TempDir())
	if err = server.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		// The test context has ended, which kills the server, so Wait reports that signal.
		if waitErr := server.Wait(); waitErr == nil {
			t.Error("redis-server stopped by itself")
		}
	})
	if err = waitListening(t.Context(), "http://"+address, 10*time.Second); err != nil {
		t.Fatal(err)
	}
	return address
}

func TestSharedStateRefusals(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
	defer s.Close()
	refuse := func(t *testing.T, cases, reason string, extra ...string) {
		t.Helper()
		file := filepath.Join(t.TempDir(), "cases")
		if err := os.WriteFile(file, []byte(cases), 0600); err != nil {
			t.Fatal(err)
		}
		args := append([]string{"--shared-state", "--python-base", s.URL, "--go-base", s.URL, "--cases", file,
			"--firestore-emulator", "127.0.0.1:1", "--firestore-proxy", "127.0.0.1:1", "--firestore-project", "demo-refused"}, extra...)
		var stderr bytes.Buffer
		if got := run(t.Context(), args, strings.NewReader(sharedManifest), io.Discard, &stderr); got != 2 || !strings.Contains(stderr.String(), reason) {
			t.Fatalf("exit %d, want %q: %s", got, reason, &stderr)
		}
	}
	good := `{` + readRow + `,` + state("") + `,"python_status":200}`
	for name, tc := range map[string]struct{ cases, reason string }{
		"no state":         {`{` + readRow + `,"python_status":200}`, "need a state"},
		"no status":        {`{` + readRow + `,` + state("") + `}`, "python_status"},
		"unmounted":        {`{"method":"DELETE","path":"/rows/r1",` + state("") + `,"python_status":200}`, "no eligible route"},
		"body on a read":   {`{` + readRow + `,"body":{"json":{}},` + state("") + `,"python_status":200}`, "takes no body"},
		"two bodies":       {`{"method":"POST","path":"/files","body":{"json":{},"base64":""},` + state("") + `,"python_status":200}`, "exactly one"},
		"unknown profile":  {`{` + readRow + `,` + state(`,"profile":"other"`) + `,"python_status":200}`, "unknown profile"},
		"ignored setting":  {`{` + readRow + `,` + state(`,"marker":"is_locked"`) + `,"python_status":200}`, "need a row profile"},
		"env not declared": {`{` + readRow + `,` + state(`,"profile":"kill_switch_off","switch":{"env":"ROWS_ENABLED","off":"false"}`) + `,"python_status":404}`, "not started with"},
		"redis without db": {`{` + readRow + `,` + state(`,"redis":{"k":"v"}`) + `,"python_status":200}`, "needs --redis"},
		"shared owner":     {good + "\n" + good, "shares its owner"},
	} {
		t.Run(name, func(t *testing.T) { refuse(t, tc.cases, tc.reason) })
	}
	for name, args := range map[string][]string{
		"remote emulator": {"--firestore-emulator", "192.0.2.1:8080"}, "remote redis": {"--redis", "192.0.2.1:6379"},
		"public proxy": {"--firestore-proxy", "0.0.0.0:80"}, "no port": {"--firestore-proxy", "127.0.0.1"},
		"remote server": {"--go-base", "http://192.0.2.1"},
	} {
		t.Run(name, func(t *testing.T) {
			reason := "loopback"
			if name == "no port" {
				reason = "needs a port"
			}
			refuse(t, good, reason, args...)
		})
	}
	refuse(t, good, "demo-*", "--firestore-project", "ordinary")
	refuse(t, good, "--ignore-documents", "--ignore-documents", "users/*")
	refuse(t, good, "--ignore-documents", "--ignore-documents", "sweeps/*,*/*")
	refuse(t, good, "--concurrency", "--concurrency", "1")
	refuse(t, good, "--require-coverage", "--require-coverage")
	if calls.Load() != 0 {
		t.Fatal("request sent")
	}
}

// The default mode must refuse everything shared-state mode adds, before any request.
func TestReadOnlyModeRefusesSharedState(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
	defer s.Close()
	for _, bad := range []string{
		`{"method":"GET","path":"/items/7","state":{"owner":"u1"}}`,
		`{"method":"GET","path":"/items/7","body":{"json":{}}}`,
		`{"method":"GET","path":"/items/7","python_status":200}`,
		`{"method":"GET","path":"/items/7","atomic":["a/b"]}`,
		`{"method":"POST","path":"/items/list"}`,
	} {
		invoke(t, s.URL, s.URL, bad, 2)
	}
	for _, flag := range []string{"--firestore-emulator", "--firestore-proxy", "--firestore-project", "--redis", "--server-env", "--baseline", "--ignore-documents"} {
		invoke(t, s.URL, s.URL, one, 2, flag, "x")
	}
	if calls.Load() != 0 {
		t.Fatal("request sent")
	}
}
