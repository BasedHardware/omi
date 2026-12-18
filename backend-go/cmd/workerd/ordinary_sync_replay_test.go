package main

import (
	"net"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type ordinaryReplayInput struct {
	Project      string `json:"Project"`
	Origin       string `json:"Origin"`
	Key          string `json:"Key"`
	Owner        string `json:"Owner"`
	Conversation string `json:"Conversation"`
}

func replayLocalDependencies(input ordinaryReplayInput, emulator, databaseURL string) (*url.URL, bool) {
	database, dbErr := url.Parse(databaseURL)
	origin, originErr := url.Parse(input.Origin)
	if !strings.HasPrefix(input.Project, "demo-sync-replay-") || len(input.Project) <= len("demo-sync-replay-") ||
		!replayDocumentID(input.Project) || !replayDocumentID(input.Owner) || !replayDocumentID(input.Conversation) ||
		crypt.Check(input.Key) != nil || !loopbackReplayEndpoint(emulator) ||
		dbErr != nil || database.Scheme != "postgres" || !loopbackReplayEndpoint(database.Host) ||
		database.RawQuery != "sslmode=disable" || database.Fragment != "" ||
		originErr != nil || origin.Scheme != "http" || !loopbackReplayEndpoint(origin.Host) ||
		origin.User != nil || origin.Path != "" || origin.RawQuery != "" || origin.ForceQuery || origin.Fragment != "" {
		return nil, false
	}
	return origin, true
}

func replayDocumentID(id string) bool {
	return id != "" && id != "." && id != ".." && len(id) <= 128 && !strings.ContainsAny(id, "/\r\n")
}

func replayCause(reason *queue.Cause) queue.Cause {
	if reason == nil {
		return queue.CauseNone
	}
	for _, kind := range workerdKinds() {
		if slices.Contains(kind.Causes, *reason) {
			return *reason
		}
	}
	switch *reason {
	case queue.CauseAllowanceExhausted, queue.CauseNone, queue.CauseLeaseExpired, queue.CauseHandlerPanic, queue.CauseReconcileExhausted, queue.CauseUnknown:
		return *reason
	default:
		return queue.CauseUnknown
	}
}

func loopbackReplayEndpoint(address string) bool {
	host, port, err := net.SplitHostPort(address)
	number, portErr := strconv.ParseUint(port, 10, 16)
	return err == nil && host == "127.0.0.1" && portErr == nil && number > 0
}

func TestOrdinaryReplayRejectsNonlocalDependencies(t *testing.T) {
	t.Parallel()
	const emulator = "127.0.0.1:8080"
	const database = "postgres://fixture@127.0.0.1:5432/postgres?sslmode=disable"
	input := ordinaryReplayInput{
		Project: "demo-sync-replay-fixture", Origin: "http://127.0.0.1:8001",
		Key: strings.Repeat("x", crypt.MinSecretBytes), Owner: "fixture-owner", Conversation: "fixture-conversation",
	}
	if _, ok := replayLocalDependencies(input, emulator, database); !ok {
		t.Fatal("local fixture refused")
	}
	for _, tc := range []struct {
		name, emulator, database, origin string
	}{
		{"remote emulator", "remote.invalid:8080", database, input.Origin},
		{"remote database", emulator, "postgres://fixture@remote.invalid:5432/postgres?sslmode=disable", input.Origin},
		{"database fallback", emulator, database + "&host=remote.invalid", input.Origin},
		{"remote provider", emulator, database, "http://remote.invalid:8001"},
		{"provider port zero", emulator, database, "http://127.0.0.1:0"},
		{"provider credentials", emulator, database, "http://fixture@127.0.0.1:8001"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			copyInput := input
			copyInput.Origin = tc.origin
			if _, ok := replayLocalDependencies(copyInput, tc.emulator, tc.database); ok {
				t.Fatal("invalid replay dependency accepted")
			}
		})
	}
}

func TestOrdinaryReplaySanitizesCause(t *testing.T) {
	t.Parallel()
	invalid := queue.Cause("synthetic secret\n")
	valid := finalization.CauseChanged
	if replayCause(&invalid) != queue.CauseUnknown || replayCause(&valid) != valid || replayCause(nil) != queue.CauseNone {
		t.Fatal("replay cause must come from the queue or handler registry")
	}
}
