//go:build cgo && libopus && silero

package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"math"
	"net/http"
	"os"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
)

// Verify the bytes and the continuous 512-sample grid Python receives across
// LEP1 batches, using the same synthetic speech as the two adapter oracles.
func TestNativeEdgeMatchesPythonAcrossBatches(t *testing.T) {
	var speech struct {
		Frames []struct {
			Packet []byte `json:"in"`
			PCM    []byte `json:"out"`
		} `json:"frames"`
	}
	var probabilities map[string][]float64
	readFixture(t, "../../internal/adapters/opusdec/testdata/speech_16k_fs320.json", &speech)
	readFixture(t, "../../internal/adapters/silero/testdata/probabilities.json", &probabilities)
	want := probabilities["speech_16k_fs320"]
	client, receiver := nativeSockets(t)
	for _, frame := range speech.Frames {
		send(t, client, websocket.BinaryMessage, frame.Packet)
	}
	send(t, client, websocket.TextMessage, []byte("barrier"))

	frames, windows, samples := 0, 0, 0
	for seq := uint32(0); ; seq++ {
		kind, data, err := receiver.ReadMessage()
		if err != nil {
			t.Fatal(err)
		}
		if kind == websocket.TextMessage {
			if string(data) != "barrier" || seq < 2 {
				t.Fatalf("unexpected barrier after %d batches", seq)
			}
			break
		}
		b, err := lep.Decode(data)
		if err != nil || b.Seq != seq || b.Kind != lep.KindAudio || b.Rate != 16000 {
			t.Fatalf("invalid audio batch %d: %v", seq, err)
		}
		for _, f := range b.Frames {
			if frames >= len(speech.Frames) || !bytes.Equal(f.Raw, speech.Frames[frames].Packet) ||
				!bytes.Equal(f.PCM, speech.Frames[frames].PCM) {
				t.Fatalf("frame %d differs from Python", frames)
			}
			frames++
			samples += len(f.PCM) / 2
		}
		if windows+len(b.VAD.Probs) != samples/lep.VADWindow {
			t.Fatalf("batch %d did not carry exactly its completed windows", seq)
		}
		if len(b.VAD.Probs) > 0 && b.VAD.FirstWindowSample != uint64(windows)*lep.VADWindow {
			t.Fatalf("misaligned VAD block at window %d", windows)
		}
		for _, p := range b.VAD.Probs {
			if windows >= len(want) || math.Abs(float64(p)-want[windows]) > 1e-4 || (p > .5) != (want[windows] > .5) {
				t.Fatalf("window %d differs from Python", windows)
			}
			windows++
		}
	}
	if frames != len(speech.Frames) || windows == 0 || windows != len(want) {
		t.Fatalf("received %d frames and %d windows, want %d and %d", frames, windows, len(speech.Frames), len(want))
	}
}

func readFixture(t *testing.T, path string, into any) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, into); err != nil {
		t.Fatal(err)
	}
}

func nativeSockets(t *testing.T) (*websocket.Conn, *websocket.Conn) {
	t.Helper()
	accepted := make(chan *websocket.Conn, 1)
	server, _ := testRelayWithModel(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Omi-Edge") != "lep1" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		upgrader := websocket.Upgrader{}
		ws, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		accepted <- ws
	}, 100, "../../../backend/utils/stt/assets/silero_vad.onnx")
	payload := base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"test"}`))
	client := dialRelay(t, server.URL+"/v4/listen?codec=opus_fs320&sample_rate=16000",
		http.Header{"Authorization": {"Bearer e30." + payload + ".test"}})
	var receiver *websocket.Conn
	select {
	case receiver = <-accepted:
	case <-time.After(3 * time.Second):
		t.Fatal("no LEP1 handshake")
	}
	t.Cleanup(func() { closeQuietly(receiver) })
	if err := receiver.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	// An ordered marker proves the relay consumed the control before audio arrives.
	send(t, receiver, websocket.TextMessage, []byte(`{"type":"edge_control","version":1,"coalesce_ms":200,"vad":true}`))
	send(t, receiver, websocket.TextMessage, []byte("ready"))
	if _, data, err := client.ReadMessage(); err != nil || string(data) != "ready" {
		t.Fatalf("missing ready marker: %v", err)
	}
	return client, receiver
}
