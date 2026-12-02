package finalizationdocs

import (
	"crypto/sha256"
	"fmt"
	"os"
	"os/exec"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const previousMemoToken = "0123456789abcdef0123456789abcdef"

func seedPrivacyToken(t *testing.T, bench docstoretest.Bench, owner string) (string, time.Time) {
	t.Helper()
	path := fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(owner)))
	put(t, bench, path, document{"memo_token": previousMemoToken, "memo_schema": 1, "generation": 7, "blocked": false, "purging": false})
	snapshot, err := bench.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return path, snapshot.UpdateTime
}

func assertPrivacyTokenRotated(t *testing.T, bench docstoretest.Bench, path, owner string, previousVersion time.Time) string {
	t.Helper()
	snapshot, err := bench.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	row := snapshot.Data()
	token := field[string](row, "memo_token")
	if matched, _ := regexp.MatchString(`^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$`, token); !matched || token == previousMemoToken {
		t.Fatal("expected a fresh Python-compatible memo token")
	}
	if row["generation"] != int64(7) || row["memo_schema"] != int64(1) || row["blocked"] != false || row["purging"] != false {
		t.Fatal("token rotation changed live purge state")
	}
	if python := os.Getenv("OMI_TEST_PRIVACY_PYTHON"); python != "" {
		project := strings.SplitN(snapshot.Ref.Path, "/", 3)[1]
		cmd := exec.CommandContext(t.Context(), python, "tests/support/check_go_privacy_token.py", project, owner, previousMemoToken,
			previousVersion.UTC().Format(time.RFC3339Nano))
		cmd.Dir = "../../../../backend"
		cmd.Env = append(os.Environ(), "PYTHONPATH=.")
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("Python memo fence: %v\n%s", err, out)
		}
	}
	return token
}

func TestMergeCleanupRotatesPrivacyTokenOnlyOnMutation(t *testing.T) {
	t.Parallel()
	store, bench, live, claim, base := cleanupFixture(t)
	store.MergeRetraction = recordedRetraction{}
	path, revision := seedPrivacyToken(t, bench, claim.Owner)
	if err := store.CleanupMergeSource(t.Context(), live, claim, "a"); err != nil {
		t.Fatal(err)
	}
	token := assertPrivacyTokenRotated(t, bench, path, claim.Owner, revision)
	source, err := docstore.Doc("users", claim.Owner, "conversations", "b")
	if err != nil {
		t.Fatal(err)
	}
	if err := bench.Store.Fenced(t.Context(), live, claim.Owner, func(tx *docstore.Tx) error {
		return tx.Update(source, document{"test_metadata": true})
	}); err != nil {
		t.Fatal(err)
	}
	if err := store.CleanupMergeSource(t.Context(), live, claim, "a"); err != nil {
		t.Fatal(err)
	}
	if bench.Exists(t, base+"a") || read(t, bench, path)["memo_token"] != token {
		t.Fatal("cleanup replay or metadata update changed the epoch")
	}
}

func TestSmartAbsorbRotatesPrivacyToken(t *testing.T) {
	t.Parallel()
	store, bench, live, claim := admitted(t)
	beginClaim(t, store, live, claim)
	plan := seedAbsorbPair(t, store, bench, claim)
	owner := claim.Intent.Ref.Owner
	path, revision := seedPrivacyToken(t, bench, owner)
	if _, err := store.Absorb(t.Context(), live, claim, plan); err != nil {
		t.Fatal(err)
	}
	assertPrivacyTokenRotated(t, bench, path, owner, revision)
}
