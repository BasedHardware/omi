//go:build cgo && libopus

package main

import (
	"encoding/base64"
	"strings"
	"testing"

	"github.com/gorilla/websocket"
)

func TestLiveHandlerOpus(t *testing.T) {
	f := newReplayRig(t)
	c, p := f.connect(t, strings.Replace(batchPath, "pcm16", "opus_fs320", 1))
	packet, err := base64.StdEncoding.DecodeString("SAvkwTbsxYA=")
	if err != nil {
		t.Fatal(err)
	}
	for range 10 {
		send(t, c, websocket.BinaryMessage, packet)
		if len(readReplay(t, p, websocket.BinaryMessage)) != 640 {
			t.Fatal("invalid decoded frame")
		}
	}
	send(t, p, websocket.TextMessage, []byte(firstWord))
	projection(t, c, "Hello")
	closeQuietly(c)
	readReplay(t, p, websocket.TextMessage)
	send(t, p, websocket.TextMessage, []byte(`{"finished":true}`))
	f.sessions.Wait()
	f.transcript(t, "Hello")
}
