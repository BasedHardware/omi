package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const probeRate = 8000

// The seed is public fixture input. Never take the shared secret on argv or
// echo flag errors, handshake errors or peer-supplied close reasons.
func mirrorProbe(args []string, lookup lookupEnv, out io.Writer) int {
	flags := flag.NewFlagSet("mirror-probe", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	uid := flags.String("uid", "", "synthetic owner")
	seed := flags.String("seed", "", "fixture seed")
	if flags.Parse(args) != nil || flags.NArg() != 0 || strings.TrimSpace(*uid) == "" || *seed == "" {
		fmt.Fprintln(out, "usage: pushd mirror-probe -uid SYNTHETIC_OWNER -seed SEED")
		return 2
	}
	cfg, err := readConfig(lookup)
	if err != nil || !cfg.mirrorOnly {
		fmt.Fprintln(out, "mirror-probe requires configured mirror mode")
		return 2
	}
	_, port, err := net.SplitHostPort(cfg.addr)
	if err != nil {
		return 2
	}
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		return 1
	}
	key := sha256.Sum256([]byte(*seed))
	url := fmt.Sprintf("ws://127.0.0.1:%s%s?sample_rate=%d&audio_timeline=2&mirror_id=%x", port, mirrorPath, probeRate, id)
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return 2
	}
	req.Header.Set(sharedSecretHeader, string(cfg.sharedSecret))
	req.Header.Set("X-Mirror-Owner", *uid)
	req.Header.Set("X-Mirror-Key", hex.EncodeToString(key[:]))
	if !sendProbe(req, out) {
		fmt.Fprintln(out, "mirror-probe stream failed")
		return 1
	}
	return 0
}

// The route logs its result asynchronously. Compute the expected row from
// the exact frames sent, so Release can join it to that log by mirror_id.
func sendProbe(req *http.Request, out io.Writer) bool {
	ctx := req.Context()
	client := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	ws, _, err := websocket.Dial(ctx, req.URL.String(), &websocket.DialOptions{HTTPClient: client, HTTPHeader: req.Header})
	if err != nil {
		return false
	}
	defer func() {
		if err := ws.CloseNow(); err != nil && !errors.Is(err, net.ErrClosed) {
			fmt.Fprintln(out, "mirror-probe socket cleanup failed")
		}
	}()
	kind, ack, err := ws.Read(ctx)
	if err != nil || kind != websocket.MessageBinary || !bytes.Equal(ack, pushd.AudioTimelineAckFrame()) {
		return false
	}

	m := newMirror(req, probeRate)
	session := pushd.NewSession(pushd.Params{SampleRate: probeRate}, "", true, pushd.Settings{PrivateCloudSync: true}, newMetrics())
	defer session.Close()
	saw103 := false
	for _, data := range probeFrames() {
		f, err := pushd.ParseFrame(data)
		if err != nil || m.accept(session.Handle(f, time.Time{})) != nil {
			return false
		}
		saw103 = saw103 || f.Op == pushd.OpConversationID
		if err := ws.Write(ctx, websocket.MessageBinary, data); err != nil {
			return false
		}
	}
	if m.cut() != nil || ws.Close(websocket.StatusNormalClosure, "") != nil {
		return false
	}
	_, err = fmt.Fprintf(out, "mirror_id=%s windows=%d samples=%d digest=%s saw103=%t close_code=%d\n",
		m.id, m.windows, m.samples, m.digest(), saw103, websocket.StatusNormalClosure)
	return err == nil
}

func probeFrames() [][]byte {
	frame := func(op pushd.Opcode) []byte { return binary.LittleEndian.AppendUint32(nil, uint32(op)) }
	audio := func(start float64) []byte {
		header := binary.LittleEndian.AppendUint64(frame(pushd.OpAudio), math.Float64bits(start))
		pcm := make([]byte, 4*probeRate) // two seconds of synthetic PCM16
		for i := range pcm {
			pcm[i] = byte(i % 256)
		}
		return append(header, pcm...)
	}
	// One second missing before t=3. Both controls and the close cut nonempty windows.
	return [][]byte{audio(0), audio(3), append(frame(pushd.OpConversationID), "probe"...),
		audio(5), append(frame(pushd.OpProcess), `{"conversation_id":"probe","finalization_route":"external"}`...), audio(7)}
}
