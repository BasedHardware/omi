// Package deletionmarkercachetest marks an account as being deleted the way Python's marker
// writers do, so a test of apid's gate with the marker cache on sees the write as production does.
package deletionmarkercachetest

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Begin and End are Python's _BEGIN and _END (backend/database/fsr_read_cache.py);
// deletionmarkercache's TestScriptsArePythons checks they are byte-identical.
const (
	Begin = "\nredis.call('SADD', KEYS[2], ARGV[1])\nredis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])\nreturn 1\n"
	End   = "\nredis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])\nredis.call('SREM', KEYS[2], ARGV[1])\nreturn 1\n"
)

// Mark writes uid's account_deletions marker inside Python's writer fence
// (fsr_read_cache.writing: _BEGIN, the Firestore write, _END), as every marker writer in
// backend/database/users.py and account_deletion_grace.py does. A marker written without it
// (docstoretest.Bench.Mark) is invisible to a cached absent answer for up to 30 s.
func Mark(tb testing.TB, client *redisx.Client, bench docstoretest.Bench, uid string, fields map[string]any) {
	tb.Helper()
	root := `fsr:s4:v2:["deletion_marker_cache","` + uid + `"]`
	token := "test-writer-" + uid
	run := func(script string, args ...string) {
		tb.Helper()
		argv := append([]string{"EVAL", script, "2", root + ":generation", root + ":writers"}, args...)
		if _, err := client.Do(tb.Context(), argv...); err != nil {
			tb.Fatal(err)
		}
	}
	run(Begin, token, "60") // Python's _generation_ttl: 2 × 30 s
	bench.Mark(tb, uid, fields)
	run(End, token, token+"-end", "60")
}
