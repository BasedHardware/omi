package main

import (
	"context"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type blockedClear struct {
	recordTokens
	started, resume chan struct{}
	once            sync.Once
}

func (b *blockedClear) Clear(ctx context.Context, uid, cid, token string) error {
	b.once.Do(func() {
		close(b.started)
		<-b.resume
	})
	return b.recordTokens.Clear(ctx, uid, cid, token)
}

func TestCloseScanKeepsReceivingAndPreservesReplacementToken(t *testing.T) {
	f := newCustodyFixture()
	s := privateCloudSinks(f)
	block := &blockedClear{recordTokens: s.custody.tokens, started: make(chan struct{}), resume: make(chan struct{})}
	s.custody.tokens = block
	h := startHarness(t, testConfig(), s)
	resume := sync.OnceFunc(func() { close(block.resume) })
	defer resume()
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(1, seconds(1)))
	send(t, ws, frameOf(pushd.OpConversationID, "b"))
	select {
	case <-block.started:
	case <-time.After(2 * ioTimeout):
		t.Fatal("scan did not start Clear")
	}
	first := tokenOf(t, f.j, "a")
	send(t, ws, audioFrame(2, seconds(1)))
	eventually(t, "audio on b during Clear", func() bool { return f.j.count("append:b") == 1 })
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(3, seconds(1)))
	eventually(t, "new audio on a during Clear", func() bool { return f.j.count("append:a") == 2 })
	second := f.tokens.token("a")
	if second == "" || first == second {
		t.Fatalf("reused closing token: %q", f.j.all())
	}
	resume()
	eventually(t, "old token cleared", func() bool { return f.j.count("clear:a:"+first) == 1 })
	hangUp(t, ws)
	eventually(t, "both seals", func() bool { return f.j.count("seal:") == 2 })
	requireOrder(t, f.j, "begin:a:"+first, "commit:a", "append:b", "begin:a:"+second, "clear:a:"+first, "clear:a:"+second, "seal:a")
	if f.j.count("commit:a") != 2 || f.j.count("clear:a:") != 2 || f.j.count("seal:a") != 1 || f.tokens.token("a") != "" {
		t.Fatalf("unexpected release: %q", f.j.all())
	}
}
