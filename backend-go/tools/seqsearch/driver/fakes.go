//go:build seqsearch

package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"sync"

	"github.com/BasedHardware/omi/backend-go/tools/seqsearch"
)

const marker = "SEQPIECE"

// pieceWAV is one synthetic piece. The marker inside tells a fake transcriber which it is.
func pieceWAV(p seqsearch.Piece) []byte {
	data := make([]byte, seqsearch.PieceSeconds*32000)
	if !p.Silent() {
		copy(data[16000:], fmt.Sprintf("%s%d%d", marker, p.Rec, p.N))
	}
	le := binary.LittleEndian
	head := le.AppendUint32([]byte("RIFF"), uint32(36+len(data)))
	head = le.AppendUint32(append(head, "WAVEfmt "...), 16)
	for _, n := range []uint32{0x00010001, 16000, 32000, 0x00100002} {
		head = le.AppendUint32(head, n)
	}
	return append(le.AppendUint32(append(head, "data"...), uint32(len(data))), data...)
}

func pieceOf(audio []byte) (p seqsearch.Piece, ok bool) {
	_, rest, ok := bytes.Cut(audio, []byte(marker))
	if ok {
		p = seqsearch.Piece{Rec: int(rest[0] - '0'), N: int(rest[1] - '0')}
	}
	return p, ok
}

type object struct {
	data       []byte
	generation int64
}

// fakeNet answers for every outside service: object storage, the task queue, the token
// endpoint and both paid transcribers. All HTTPS from the worker ends here.
type fakeNet struct {
	mu      sync.Mutex
	dead    func() bool
	objects map[string]object
	serial  int64
	names   map[string]bool // tasks ever created
	woken   map[string]bool // notes requests the queue delivered
	files   map[string]seqsearch.Piece
	jobs    map[string]string // transcription -> file
	// hear says what the transcriber does with a piece it was paid for.
	hear func(piece seqsearch.Piece) string
	odd  []string // requests nobody expected
}

func (n *fakeNet) reset() {
	n.mu.Lock()
	defer n.mu.Unlock()
	n.objects, n.names = map[string]object{}, map[string]bool{}
	n.files, n.jobs = map[string]seqsearch.Piece{}, map[string]string{}
	n.woken, n.serial = map[string]bool{}, 0
}

// install points the default transport, which every client here uses or clones, at the fake.
func (n *fakeNet) install() {
	server := httptest.NewTLSServer(http.HandlerFunc(n.serve))
	trusted := server.Client().Transport.(*http.Transport).TLSClientConfig.RootCAs
	t := http.DefaultTransport.(*http.Transport)
	t.Proxy, t.ForceAttemptHTTP2 = nil, false
	t.TLSNextProto = map[string]func(string, *tls.Conn) http.RoundTripper{}
	t.TLSClientConfig = &tls.Config{RootCAs: trusted, ServerName: "example.com"}
	address := server.Listener.Addr().String()
	t.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
		return new(net.Dialer).DialContext(ctx, "tcp", address)
	}
}

func (n *fakeNet) put(name string, data []byte) int64 {
	n.serial++
	n.objects[name] = object{data, n.serial}
	return n.serial
}

func (n *fakeNet) serve(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil || n.dead() {
		panic(http.ErrAbortHandler) // a dead worker reaches nobody
	}
	path := r.URL.EscapedPath()
	switch {
	case r.Host == "oauth2.googleapis.com":
		reply(w, 200, map[string]any{"access_token": "synthetic", "token_type": "Bearer", "expires_in": 3600000000})
	case strings.Contains(path, "/storage/v1/b/"):
		n.storage(w, r, path, body)
	case r.Host == "cloudtasks.googleapis.com":
		n.createTask(w, body)
	case strings.Contains(r.Host, "soniox"):
		n.soniox(w, r, body)
	case strings.Contains(r.Host, "modulate"):
		n.modulate(w, body)
	default:
		n.mu.Lock()
		n.odd = append(n.odd, r.Method+" "+r.Host+path)
		n.mu.Unlock()
		reply(w, 404, nil)
	}
}

func reply(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(value)
}

func (n *fakeNet) storage(w http.ResponseWriter, r *http.Request, path string, body []byte) {
	n.mu.Lock()
	defer n.mu.Unlock()
	describe := func(name string) {
		o := n.objects[name]
		reply(w, 200, map[string]any{"name": name, "bucket": "synthetic", "generation": strconv.FormatInt(o.generation, 10), "size": strconv.Itoa(len(o.data))})
	}
	if r.Method == http.MethodPost {
		// Multipart: a JSON part with the name, then the bytes, which are base64 text.
		_, rest, _ := bytes.Cut(body, []byte("\r\n\r\n"))
		var meta struct{ Name string }
		json.NewDecoder(bytes.NewReader(rest)).Decode(&meta)
		_, rest, _ = bytes.Cut(rest, []byte("\r\n\r\n"))
		data, _, _ := bytes.Cut(rest, []byte("\r\n--"))
		want, _ := strconv.ParseInt(r.URL.Query().Get("ifGenerationMatch"), 10, 64)
		if n.objects[meta.Name].generation != want {
			reply(w, 412, map[string]any{"error": map[string]any{"code": 412}})
			return
		}
		n.put(meta.Name, bytes.Clone(data))
		describe(meta.Name)
		return
	}
	_, escaped, _ := strings.Cut(path, "/o/")
	name, _ := url.PathUnescape(escaped)
	o, found := n.objects[name]
	if want := r.URL.Query().Get("generation"); !found || want != "" && want != strconv.FormatInt(o.generation, 10) {
		reply(w, 404, map[string]any{"error": map[string]any{"code": 404}})
		return
	}
	switch {
	case r.Method == http.MethodDelete:
		delete(n.objects, name)
		w.WriteHeader(204)
	case r.URL.Query().Get("alt") == "media":
		w.Write(o.data)
	default:
		describe(name)
	}
}

func (n *fakeNet) createTask(w http.ResponseWriter, body []byte) {
	var request struct {
		Task struct {
			Name        string
			HTTPRequest struct{ Body []byte }
		}
	}
	var payload struct{ Kind, Key string }
	json.Unmarshal(body, &request)
	json.Unmarshal(request.Task.HTTPRequest.Body, &payload)
	n.mu.Lock()
	defer n.mu.Unlock()
	if n.names[request.Task.Name] {
		reply(w, 409, map[string]any{"error": map[string]any{"code": 409, "status": "ALREADY_EXISTS"}})
		return
	}
	n.names[request.Task.Name] = true
	n.woken[payload.Key] = payload.Kind == "sync_reprocess"
	reply(w, 200, map[string]any{"name": request.Task.Name})
}

// listen decides what a paid transcriber answers. It reports false when it already did.
func (n *fakeNet) listen(w http.ResponseWriter, piece seqsearch.Piece, known bool) (text string, ok bool) {
	if !known {
		reply(w, 400, nil)
		return "", false
	}
	switch n.hear(piece) {
	case seqsearch.HearFail, seqsearch.HearBroken:
		reply(w, 500, nil)
		return "", false
	case seqsearch.HearLost:
		panic(http.ErrAbortHandler)
	case seqsearch.HearEmpty:
		return "", true
	}
	return piece.Token(), true
}

// spoken is what both paid transcribers say about one word.
func spoken(text string, speaker any) []any {
	if text == "" {
		return []any{}
	}
	return []any{map[string]any{"text": text, "start_ms": 700, "end_ms": 2200, "duration_ms": 1500, "speaker": speaker, "language": "en"}}
}

func (n *fakeNet) modulate(w http.ResponseWriter, body []byte) {
	piece, known := pieceOf(body)
	text, ok := n.listen(w, piece, known)
	if !ok {
		return
	}
	reply(w, 200, map[string]any{"text": "", "duration_ms": seqsearch.PieceSeconds * 1000, "utterances": spoken(text, 1)})
}

func (n *fakeNet) soniox(w http.ResponseWriter, r *http.Request, body []byte) {
	n.mu.Lock()
	defer n.mu.Unlock()
	n.serial++
	id := fmt.Sprintf("00000000-0000-4000-8000-%012d", n.serial)
	path := strings.TrimPrefix(r.URL.Path, "/v1")
	switch {
	case r.Method == http.MethodDelete:
		w.WriteHeader(204)
	case r.Method == http.MethodPost && path == "/files":
		n.files[id], _ = pieceOf(body)
		reply(w, 201, map[string]any{"id": id})
	case r.Method == http.MethodPost && path == "/transcriptions":
		var in struct {
			File string `json:"file_id"`
		}
		json.Unmarshal(body, &in)
		piece, known := n.files[in.File]
		if text, ok := n.listen(w, piece, known); ok {
			n.jobs[id] = text
			reply(w, 201, map[string]any{"id": id, "status": "completed"})
		}
	case strings.HasSuffix(path, "/transcript"):
		text := n.jobs[strings.Split(path, "/")[2]]
		reply(w, 200, map[string]any{"text": text, "tokens": spoken(text, "1")})
	default:
		reply(w, 200, map[string]any{"id": "x", "status": "completed"})
	}
}

// report is what the GPU fleet still has to tell the worker about one piece it computed.
type report struct {
	path  string
	body  map[string]any
	piece seqsearch.Piece
	how   string
}

// gpu is the separate GPU fleet: it reports what it holds, pulls once, and computes. It
// keeps every report that the worker did not answer.
func (w *world) gpu() {
	due := w.reports
	w.reports = nil
	for _, r := range due {
		w.tell(r)
	}
	code, out := w.compute("pull", map[string]any{"version": 1, "limit": 8, "backfill_slots": 8, "max_item_seconds": 400, "wait_ms": 0})
	if code != http.StatusOK {
		return
	}
	for _, raw := range list(out["leases"]) {
		lease := raw.(map[string]any)
		item := lease["item"].(map[string]any)
		identity := map[string]any{"version": 1}
		for _, k := range []string{"owner_id", "engine_epoch", "segment_id", "job_key", "token"} {
			identity[k] = lease[k]
		}
		piece, ok := pieceAt(item["capture_at"].(float64))
		if !ok {
			w.t.Fatalf("the worker leased audio nobody sent: %v", item)
		}
		grant := maps.Clone(identity)
		delete(grant, "version")
		_, answer := w.compute("authorize", map[string]any{"version": 1, "leases": []any{grant}})
		if !slices.Contains(list(answer["allowed"]), lease["segment_id"]) {
			continue
		}
		w.m.Of(piece).Sent(false)
		how := w.behavior(piece)
		r := report{path: "complete", body: identity, piece: piece, how: how}
		switch how {
		case seqsearch.HearLost:
			w.m.Of(piece).Answered(how, false)
			continue
		case seqsearch.HearFail, seqsearch.HearBroken:
			r.path = "fail"
			r.body["quarantine"] = false
		default:
			r.body["result"] = w.result(piece, item, lease, how)
		}
		if how == seqsearch.HearLate {
			w.reports = append(w.reports, r)
			continue
		}
		w.tell(r)
		if how == seqsearch.HearTwice {
			w.compute(r.path, r.body)
		}
	}
}

func (w *world) result(piece seqsearch.Piece, item, lease map[string]any, how string) map[string]any {
	words, outcome := []any{}, "no_recoverable_speech"
	if how != seqsearch.HearEmpty {
		outcome = "success"
		words = append(words, map[string]any{"word": piece.Token(), "timestamp": []any{0.7, 2.2}})
	}
	raw, _ := json.Marshal(map[string]any{"audio_seconds": seqsearch.PieceSeconds, "speech_seconds": 1.5, "words": words,
		"diarization": map[string]any{"turns": []any{map[string]any{"start": 0.5, "end": 2.5, "speaker": "SPEAKER_01"}}}})
	key := lease["segment_id"].(string)
	sealed, err := w.codec.Seal(uid, append([]byte("result:"+key+":"), raw...))
	if err != nil {
		w.t.Fatal(err)
	}
	uri := item["audio"].(map[string]any)["uri"].(string)
	name := fmt.Sprintf("%sresults/%032x", strings.TrimSuffix(strings.TrimPrefix(uri, "gs://synthetic/"), "audio"), w.serial.Add(1))
	w.net.mu.Lock()
	generation := w.net.put(name, []byte(sealed))
	w.net.mu.Unlock()
	return map[string]any{"operation": lease["operation"], "outcome": outcome, "speech_seconds": 1.5,
		"object": map[string]any{"uri": "gs://synthetic/" + name, "generation": generation}}
}

func (w *world) tell(r report) {
	code, _ := w.compute(r.path, r.body)
	switch {
	case code == http.StatusOK:
		w.m.Of(r.piece).Answered(r.how, true)
	case code == http.StatusConflict:
		w.m.Of(r.piece).Answered(seqsearch.HearFail, true)
	case code >= 500: // no answer: the fleet asks again
		w.reports = append(w.reports, r)
	default:
		w.t.Fatalf("the worker refused a %s report with %d", r.how, code)
	}
}

// compute calls the worker's GPU routes. A worker that died meanwhile answered nothing.
func (w *world) compute(action string, body map[string]any) (int, map[string]any) {
	raw, _ := json.Marshal(body)
	r := httptest.NewRequestWithContext(w.ctx, http.MethodPost, batchComputePath+action, bytes.NewReader(raw))
	r.Header.Set("Authorization", "Bearer synthetic")
	return w.call(batchComputeEndpoint{compute: w.rt.gpu, caller: func(context.Context, string) int { return http.StatusOK }}.routes(), r)
}

func (w *world) call(h http.Handler, r *http.Request) (int, map[string]any) {
	response := httptest.NewRecorder()
	h.ServeHTTP(response, r)
	if w.faults.isDead() {
		return http.StatusServiceUnavailable, nil
	}
	var out map[string]any
	json.Unmarshal(response.Body.Bytes(), &out)
	if w.trace && !strings.Contains(response.Body.String(), `"leases":[]`) {
		w.t.Logf("    %s %s: %d %.300s", r.Method, r.URL.Path, response.Code, response.Body)
	}
	return response.Code, out
}

func list(v any) []any {
	out, _ := v.([]any)
	return out
}
