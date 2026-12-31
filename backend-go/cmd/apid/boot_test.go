package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestApidBinaryCandidateControl(t *testing.T) {
	bench := docstoretest.Open(t)
	const uid = "apid-control-probe"
	ref := bench.Raw.Doc("users/" + uid + "/task_intelligence_control/state")
	project := strings.Split(ref.Path, "/")[1]
	keys, token := firebaseFixture(t, project, uid)
	binary := filepath.Join(t.TempDir(), "apid")
	if out, err := exec.CommandContext(t.Context(), "go", "build", "-race", "-tags", "apidfixture", "-o", binary, ".").CombinedOutput(); err != nil {
		t.Fatalf("build apid: %v\n%s", err, out)
	}

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, binary, "--unknown-sensitive-flag")
	cmd.Env = []string{}
	out, runErr := cmd.CombinedOutput()
	var event map[string]any
	if runErr == nil || json.Unmarshal(out, &event) != nil || event["level"] != "ERROR" || event["msg"] != "apid stopped" || bytes.Contains(out, []byte("sensitive")) {
		t.Fatalf("unexpected boot failure: %v %s", runErr, out)
	}

	base := startApid(t, binary, project, keys)
	client := &http.Client{Timeout: 4 * time.Second}
	defer client.CloseIdleConnections()
	for _, path := range []string{"/healthz", "/readyz"} {
		apidRequest(t, client, http.MethodGet, base+path, "", 200)
	}

	const path = "/v1/candidates/control"
	apidRequest(t, client, http.MethodGet, base+path, "", 401)
	apidRequest(t, client, http.MethodGet, base+path, "invalid-token", 401)
	assertControl := func(generation int64) {
		t.Helper()
		body := apidRequest(t, client, http.MethodGet, base+path, token, 200)
		var got control
		if err := json.Unmarshal(body, &got); err != nil || got != (control{WorkflowMode: "read", AccountGeneration: generation}) {
			t.Fatalf("control = %s; want read with generation %d (%v)", body, generation, err)
		}
	}
	assertControl(0)
	for _, mode := range []string{"off", "shadow", "write", "read", "invalid"} {
		seed := map[string]any{"workflow_mode": mode, "account_generation": int64(8), "chat_first_ui_enabled": false}
		write, err := ref.Set(t.Context(), seed)
		if err != nil {
			t.Fatal(err)
		}
		want := int64(8)
		if mode == "invalid" {
			want = 0
		}
		assertControl(want)
		stored, err := ref.Get(t.Context())
		if err != nil || !stored.UpdateTime.Equal(write.UpdateTime) {
			t.Fatalf("GET changed the control document (read error %v)", err)
		}
	}
	apidRequest(t, client, http.MethodGet, base+"/v1/candidates", token, 404)
	apidRequest(t, client, http.MethodGet, base+"/v1/candidates/example", token, 404)
	apidRequest(t, client, http.MethodPost, base+path, token, 405)
	apidRequest(t, client, http.MethodHead, base+path, token, 405)
	for _, path := range []string{"/v1/candidates", "/v1/candidates/migrate-staged", "/v1/candidates/from-conversation",
		"/v1/candidates/integrations/drain", "/v1/candidates/example/resolve", "/v1/staged-tasks/migrate", "/v1/action-items"} {
		apidRequest(t, client, http.MethodPost, base+path, token, 404)
	}
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	apidRequest(t, client, http.MethodGet, base+path, token, 403)
}

func startApid(t *testing.T, binary, project, keys string) string {
	t.Helper()
	cmd := exec.CommandContext(t.Context(), binary, "--allowlist", candidateUnit, "--listen", "127.0.0.1:0")
	cmd.Env = []string{"FIRESTORE_PROJECT=" + project, "FIRESTORE_EMULATOR_HOST=" + os.Getenv(docstoretest.HostEnv),
		"APID_FIREBASE_JWKS_FILE=" + keys}
	var logs bytes.Buffer
	cmd.Stderr = &logs
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	address := make(chan string, 1)
	var waitErr error
	go func() {
		scanner := bufio.NewScanner(stdout)
		if scanner.Scan() {
			address <- scanner.Text()
		}
		waitErr = cmd.Wait()
		close(done)
	}()
	t.Cleanup(func() {
		if killErr := cmd.Process.Kill(); killErr != nil && !errors.Is(killErr, os.ErrProcessDone) {
			t.Error(killErr)
		}
		<-done
		var event map[string]any
		if json.NewDecoder(&logs).Decode(&event) != nil || event["msg"] != "apid listening" || event["unit"] != candidateUnit || event["address"] == nil {
			t.Errorf("missing startup event: %s", logs.String())
		}
	})
	select {
	case addr := <-address:
		return "http://" + addr
	case <-done:
		t.Fatalf("apid exited before listening: %v", waitErr)
	case <-time.After(10 * time.Second):
		t.Fatal("apid startup timed out")
	}
	return ""
}

func firebaseFixture(t *testing.T, project, uid string) (string, string) {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	public := jose.JSONWebKey{Key: &key.PublicKey, KeyID: "demo-key", Algorithm: "RS256", Use: "sig"}
	keys, err := json.Marshal(jose.JSONWebKeySet{Keys: []jose.JSONWebKey{public}})
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "jwks.json")
	if writeErr := os.WriteFile(path, keys, 0600); writeErr != nil {
		t.Fatal(writeErr)
	}
	opts := (&jose.SignerOptions{}).WithHeader("kid", public.KeyID)
	signer, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: key}, opts)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(-time.Second)
	token, err := jwt.Signed(signer).Claims(map[string]any{
		"sub": uid, "aud": project, "iss": "https://securetoken.google.com/" + project,
		"exp": now.Add(time.Hour).Unix(), "iat": now.Unix(), "auth_time": now.Unix(),
	}).Serialize()
	if err != nil {
		t.Fatal(err)
	}
	return path, token
}

func apidRequest(t *testing.T, client *http.Client, method, url, token string, want int) []byte {
	t.Helper()
	req, err := http.NewRequestWithContext(t.Context(), method, url, http.NoBody)
	if err != nil {
		t.Fatal(err)
	}
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	body, err := io.ReadAll(resp.Body)
	if err != nil || resp.StatusCode != want {
		t.Fatalf("%s %s: got %d %q (%v), want %d", method, url, resp.StatusCode, body, err, want)
	}
	return body
}

func TestFixtureRequiresDemoEmulator(t *testing.T) {
	keys, _ := firebaseFixture(t, "demo-proof", "owner")
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	for name, tc := range map[string]struct{ project, host string }{
		"no emulator": {"demo-proof", ""}, "non-demo project": {"ordinary", "127.0.0.1:18089"}, "remote emulator": {"demo-proof", "192.0.2.1:18089"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Setenv("FIRESTORE_PROJECT", tc.project)
			t.Setenv("FIRESTORE_EMULATOR_HOST", tc.host)
			_, err := new(batch).server(t.Context(), options{}, nil)
			if err == nil || !strings.Contains(err.Error(), "APID_FIREBASE_JWKS_FILE") {
				t.Fatalf("fixture startup error = %v", err)
			}
		})
	}
}
