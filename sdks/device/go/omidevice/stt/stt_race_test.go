package stt

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func TestParakeetDropsPCMBeforeReadyAndDeliversAfter(t *testing.T) {
	sendReady := make(chan struct{})
	received := make(chan []byte, 8)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			return
		}
		defer c.Close()
		<-sendReady
		if c.WriteJSON(map[string]string{"type": "ready"}) != nil {
			return
		}
		for {
			kind, data, err := c.ReadMessage()
			if err != nil || kind == websocket.TextMessage {
				return // client gone, or finalize: close to end its drain
			}
			received <- data
		}
	}))
	defer srv.Close()
	var once sync.Once
	release := func() { once.Do(func() { close(sendReady) }) }
	defer release()

	tr, err := NewParakeet(srv.URL, 16000, nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := tr.AppendPCM([]byte{1, 1}); err != nil {
		t.Fatalf("AppendPCM before ready: %v", err)
	}
	release()
	deadline := time.Now().Add(5 * time.Second)
	for !tr.(*wsTranscriber).ready.Load() {
		if time.Now().After(deadline) {
			t.Fatal("transcriber never became ready")
		}
		time.Sleep(time.Millisecond)
	}
	if err := tr.AppendPCM([]byte{2, 2}); err != nil {
		t.Fatalf("AppendPCM after ready: %v", err)
	}
	// Frames arrive in order, so early audio would be received first.
	select {
	case got := <-received:
		if !bytes.Equal(got, []byte{2, 2}) {
			t.Fatalf("first PCM received = %v, want only the audio sent after ready", got)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("PCM sent after ready never arrived")
	}
	if err := tr.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
}

func TestWSConcurrentAppendAndStop(t *testing.T) {
	type frame struct {
		kind int
		data string
	}
	var frames []frame
	serverDone := make(chan struct{})
	conn, closeSrv := dialTestServer(t, func(c *websocket.Conn) {
		defer close(serverDone)
		defer c.Close()
		for {
			kind, data, err := c.ReadMessage()
			if err != nil {
				return
			}
			frames = append(frames, frame{kind, string(data)})
			if kind == websocket.TextMessage {
				// Keep reading briefly: nothing may follow the finalize frame.
				_ = c.SetReadDeadline(time.Now().Add(50 * time.Millisecond))
			}
		}
	})
	defer closeSrv()

	tr := &wsTranscriber{conn: conn, finalize: parakeetFinalize, done: make(chan struct{})}
	tr.ready.Store(true)
	go func() {
		defer close(tr.done)
		readDeepgram(conn, nil)
	}()

	const writers = 8
	var wg, started sync.WaitGroup
	started.Add(writers)
	for range writers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			pcm := make([]byte, 320)
			err := tr.AppendPCM(pcm)
			started.Done()
			// Runs until Stop refuses audio, so the two always overlap.
			for err == nil {
				err = tr.AppendPCM(pcm)
			}
		}()
	}
	started.Wait()
	for range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if err := tr.Stop(); err != nil {
				t.Errorf("concurrent Stop: %v", err)
			}
		}()
	}
	wg.Wait()
	if err := tr.Stop(); err != nil {
		t.Errorf("repeated Stop: %v", err)
	}

	<-serverDone
	finalizes := 0
	for _, f := range frames {
		if f.kind == websocket.TextMessage {
			finalizes++
		} else if len(f.data) != 320 {
			t.Fatalf("corrupt PCM frame of %d bytes", len(f.data))
		}
	}
	if last := frames[len(frames)-1]; finalizes != 1 || last.data != "finalize" {
		t.Fatalf("finalize frames = %d, last kind = %d; want one, sent last", finalizes, last.kind)
	}
}

func TestWhisperConcurrentAppendAndStop(t *testing.T) {
	var mu sync.Mutex
	var transcribed int
	var ran, delivered []string
	w := &whisperBatch{
		batch: 64,
		runner: func(pcm []byte) (string, error) {
			mu.Lock()
			defer mu.Unlock()
			transcribed += len(pcm)
			ran = append(ran, string(rune('a'+len(ran)%26)))
			return ran[len(ran)-1], nil
		},
		onTranscript: func(text string) {
			mu.Lock()
			defer mu.Unlock()
			delivered = append(delivered, text)
		},
	}

	var wg, started sync.WaitGroup
	accepted := make([]int, 8)
	started.Add(len(accepted))
	for i := range accepted {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for n := 0; ; n++ {
				err := w.AppendPCM(make([]byte, 10))
				if n == 0 {
					started.Done()
				}
				if err != nil {
					return
				}
				accepted[i] += 10
			}
		}()
	}
	started.Wait()
	for range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if err := w.Stop(); err != nil {
				t.Errorf("Stop: %v", err)
			}
		}()
	}
	wg.Wait()

	total := 0
	for _, n := range accepted {
		total += n
	}
	if transcribed != total {
		t.Fatalf("transcribed %d bytes, want the %d accepted", transcribed, total)
	}
	if !slices.Equal(delivered, ran) {
		t.Fatal("transcripts were lost or delivered out of order")
	}
}

func TestWhisperHandlerMayStop(t *testing.T) {
	var w *whisperBatch
	calls := 0
	w = &whisperBatch{
		batch:  2,
		runner: func([]byte) (string, error) { return "stop", nil },
		onTranscript: func(string) {
			calls++
			if err := w.Stop(); err != nil {
				t.Errorf("Stop from handler: %v", err)
			}
		},
	}
	done := make(chan error, 1)
	go func() { done <- w.AppendPCM([]byte{1, 2}) }()
	select {
	case err := <-done:
		if err != nil || calls != 1 {
			t.Fatalf("AppendPCM = %v with %d transcripts, want one", err, calls)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("handler calling Stop deadlocked")
	}
}
