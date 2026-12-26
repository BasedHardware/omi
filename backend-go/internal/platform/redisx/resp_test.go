package redisx

import (
	"bufio"
	"io"
	"strings"
	"testing"
)

func TestEncodeFitsWriterWithoutAllocating(t *testing.T) {
	w := bufio.NewWriter(io.Discard)
	args := []string{"EVAL", strings.Repeat(" ", 160) + "return 1", "1", "rl:dev:sync_job_poll:viewer"}
	allocs := testing.AllocsPerRun(100, func() {
		if err := encode(w, args); err != nil {
			t.Fatal(err)
		}
	})
	if allocs != 0 {
		t.Errorf("encoding a poll command allocated %g times", allocs)
	}
}
