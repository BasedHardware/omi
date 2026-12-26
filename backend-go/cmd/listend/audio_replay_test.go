package main

import (
	"bytes"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/gorilla/websocket"
)

func TestLiveAudioMatchesPython(t *testing.T) {
	data, err := os.ReadFile("testdata/audio.json")
	if err != nil {
		t.Fatal(err)
	}
	var traces []struct {
		Codec   string   `json:"codec"`
		Packets [][]byte `json:"packets"`
		Wire    [][]byte `json:"wire"`
	}
	if err = json.Unmarshal(data, &traces); err != nil || len(traces) != 2 {
		t.Fatalf("fixture: %v", err)
	}
	for _, trace := range traces {
		t.Run(trace.Codec, func(t *testing.T) {
			f := replayRigFor(t, "multi")
			path := strings.Replace(batchPath, "language=en", "language=multi", 1)
			c, p := f.connect(t, strings.Replace(path, "pcm16", trace.Codec, 1))
			for _, b := range trace.Packets {
				send(t, c, websocket.BinaryMessage, b)
			}
			closeQuietly(c)
			for i, want := range trace.Wire {
				if got := readReplay(t, p, websocket.BinaryMessage); !bytes.Equal(got, want) {
					t.Fatalf("provider audio %d: got %x want %x", i, got, want)
				}
			}
			if len(readReplay(t, p, websocket.TextMessage)) != 0 {
				t.Fatal("missing end marker")
			}
			send(t, p, websocket.TextMessage, []byte(`{"finished":true}`))
			expectClosed(t, p, websocket.CloseNormalClosure)
			f.sessions.Wait()
		})
	}
}
