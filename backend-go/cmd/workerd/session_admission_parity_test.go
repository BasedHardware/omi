package main

import (
	"maps"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Python can safely treat only definite refusals as never admitted. Privacy
// fences (410) and unavailable storage (503) have their own dispositions.
// TestExternalSessionCustodyFailuresKeepWireDispositions exercises the handler
// and checks the rejection header for each admissionFailure result.
func TestAdmissionRefusalsMatchPython(t *testing.T) {
	t.Parallel()
	src, err := os.ReadFile("../../../backend/utils/batch_pipeline/go_session.py")
	if err != nil {
		t.Fatal(err)
	}
	branch := regexp.MustCompile(`(?m)^\s*if status in \{([0-9,\s]+)\}:\s+raise GoAdmissionRefused\(`).FindSubmatch(src)
	if branch == nil {
		t.Fatal("cannot find go_session.py's GoAdmissionRefused status set")
	}
	python := map[int]bool{}
	for code := range strings.SplitSeq(string(branch[1]), ",") {
		status, parseErr := strconv.Atoi(strings.TrimSpace(code))
		if parseErr != nil {
			t.Fatal(parseErr)
		}
		python[status] = true
	}
	// authFunded also refuses disabled BYOK before calling admit.
	refused := map[int]bool{http.StatusForbidden: true}
	for _, failure := range []error{session.ErrExpired, session.ErrInvalid, sessionstore.ErrReceiptConflict} {
		status, _ := admissionFailure(failure)
		refused[status] = true
	}
	if !maps.Equal(refused, python) {
		t.Fatalf("workerd refusal statuses %v differ from go_session.py %v", refused, python)
	}
}
