//go:build seqsearch

package main

import (
	"bytes"
	"context"
	"crypto/sha256"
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
func pieceWAV(rec, piece int) []byte {
	data := make([]byte, seqsearch.PieceSeconds*32000)
	if !seqsearch.Silent(rec, piece) {
		copy(data[16000:], fmt.Sprintf("%s%d%d", marker, rec, piece))
	}
	le := binary.LittleEndian
	head := le.AppendUint32([]byte("RIFF"), uint32(36+len(data)))
	head = le.AppendUint32(append(head, "WAVEfmt "...), 16)
	for _, n := range []uint32{0x00010001, 16000, 32000, 0x00100002} {
		head = le.AppendUint32(head, n)
	}
	return append(le.AppendUint32(append(head, "data"...), uint32(len(data))), data...)
}

func pieceOf(audio []byte) (key [2]int, ok bool) {
	_, rest, ok := bytes.Cut(audio, []byte(marker))
	if !ok || len(rest) < 2 {
		return key, false
	}
	return [2]int{int(rest[0] - '0'), int(rest[1] - '0')}, true
}

type object struct {
	data       []byte
	generation int64
}

type task struct{ kind, key string }

// fakeNet answers for every outside service: object storage, the task queue, the token
// endpoint and both paid transcribers. All HTTPS from the worker ends here.
type fakeNet struct {
	mu      sync.Mutex
	dead    func() bool
	objects map[string]object
	serial  int64
	names   map[string]bool // tasks ever created
	tasks   []task
	files   map[string][2]int
	jobs    map[string]string // transcription -> file
	// hear says what the transcriber does with a piece it was paid for.
	hear func(piece [2]int) string
	odd  []string // requests nobody expected
}

func (n *fakeNet) reset() {
	n.mu.Lock()
	defer n.mu.Unlock()
	n.objects, n.names = map[string]object{}, map[string]bool{}
	n.files, n.jobs = map[string][2]int{}, map[string]string{}
	n.tasks, n.serial = nil, 0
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
	n.mu.Lock()
	defer n.mu.Unlock()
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
		var meta struct {
			Name string `json:"name"`
		}
		json.NewDecoder(bytes.NewReader(rest)).Decode(&meta)
		_, rest, _ = bytes.Cut(rest, []byte("\r\n\r\n"))
		data, _, _ := bytes.Cut(rest, []byte("\r\n--"))
		want, _ := strconv.ParseInt(r.URL.Query().Get("ifGenerationMatch"), 10, 64)
		if n.objects[meta.Name].generation != want {
			reply(w, 412, map[string]any{"error": map[string]any{"code": 412}})
			return
		}
		n.serial++
		n.objects[meta.Name] = object{bytes.Clone(data), n.serial}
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
			Name        string `json:"name"`
			HTTPRequest struct {
				Body []byte `json:"body"`
			} `json:"httpRequest"`
		} `json:"task"`
	}
	var payload struct {
		Kind string `json:"kind"`
		Key  string `json:"key"`
	}
	if json.Unmarshal(body, &request) != nil || json.Unmarshal(request.Task.HTTPRequest.Body, &payload) != nil {
		reply(w, 400, nil)
		return
	}
	n.mu.Lock()
	defer n.mu.Unlock()
	if n.names[request.Task.Name] {
		reply(w, 409, map[string]any{"error": map[string]any{"code": 409, "status": "ALREADY_EXISTS"}})
		return
	}
	n.names[request.Task.Name] = true
	n.tasks = append(n.tasks, task{payload.Kind, payload.Key})
	reply(w, 200, map[string]any{"name": request.Task.Name})
}

func (n *fakeNet) modulate(w http.ResponseWriter, body []byte) {
	piece, ok := pieceOf(body)
	if !ok {
		reply(w, 400, nil)
		return
	}
	utterances := []any{}
	switch n.hear(piece) {
	case seqsearch.HearFail, seqsearch.HearBroken:
		reply(w, 500, nil)
		return
	case seqsearch.HearLost:
		panic(http.ErrAbortHandler)
	case seqsearch.HearEmpty:
	default:
		utterances = append(utterances, map[string]any{"text": seqsearch.Token(piece[0], piece[1]), "start_ms": 700, "duration_ms": 1500, "speaker": 1, "language": "en"})
	}
	reply(w, 200, map[string]any{"text": "", "duration_ms": seqsearch.PieceSeconds * 1000, "utterances": utterances})
}

func (n *fakeNet) soniox(w http.ResponseWriter, r *http.Request, body []byte) {
	n.mu.Lock()
	defer n.mu.Unlock()
	path := strings.TrimPrefix(r.URL.Path, "/v1")
	id := func(kind string) string {
		n.serial++
		sum := sha256.Sum256([]byte(kind + strconv.FormatInt(n.serial, 10)))
		return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
	}
	switch {
	case r.Method == http.MethodDelete:
		w.WriteHeader(204)
	case r.Method == http.MethodPost && path == "/files":
		piece, ok := pieceOf(body)
		if !ok {
			reply(w, 400, nil)
			return
		}
		file := id("file")
		n.files[file] = piece
		reply(w, 201, map[string]any{"id": file})
	case r.Method == http.MethodPost && path == "/transcriptions":
		var in struct {
			File string `json:"file_id"`
		}
		json.Unmarshal(body, &in)
		piece, ok := n.files[in.File]
		if !ok {
			reply(w, 400, nil)
			return
		}
		how := n.hear(piece)
		switch how {
		case seqsearch.HearFail, seqsearch.HearBroken:
			reply(w, 500, nil)
			return
		case seqsearch.HearLost:
			panic(http.ErrAbortHandler)
		}
		job := id("job")
		n.jobs[job] = seqsearch.Token(piece[0], piece[1])
		if how == seqsearch.HearEmpty {
			n.jobs[job] = ""
		}
		reply(w, 201, map[string]any{"id": job, "status": "completed"})
	case strings.HasSuffix(path, "/transcript"):
		text := n.jobs[strings.TrimSuffix(strings.TrimPrefix(path, "/transcriptions/"), "/transcript")]
		tokens := []any{}
		if text != "" {
			tokens = append(tokens, map[string]any{"text": text, "start_ms": 700, "end_ms": 2200, "speaker": "1", "language": "en"})
		}
		reply(w, 200, map[string]any{"text": text, "tokens": tokens})
	default:
		reply(w, 200, map[string]any{"id": "x", "status": "completed"})
	}
}

// report is what the GPU fleet still has to tell the worker about one piece it computed.
type report struct {
	path  string
	body  map[string]any
	piece [2]int
	how   string
	keep  bool // held back until the next pull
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
		w.m.Sent(piece[0], piece[1], false)
		how := w.behavior(piece)
		r := report{path: "complete", body: identity, piece: piece, how: how, keep: how == seqsearch.HearLate}
		switch how {
		case seqsearch.HearLost:
			w.m.Answered(piece[0], piece[1], how, false)
			continue
		case seqsearch.HearFail, seqsearch.HearBroken:
			r.path = "fail"
			r.body["quarantine"] = false
		default:
			r.body["result"] = w.result(piece, item, lease, how)
		}
		if r.keep {
			w.reports = append(w.reports, r)
			continue
		}
		w.tell(r)
		if how == seqsearch.HearTwice {
			w.compute(r.path, r.body)
		}
	}
}

func (w *world) result(piece [2]int, item, lease map[string]any, how string) map[string]any {
	words, outcome := []any{}, "no_recoverable_speech"
	if how != seqsearch.HearEmpty {
		outcome = "success"
		words = append(words, map[string]any{"word": seqsearch.Token(piece[0], piece[1]), "timestamp": []any{0.7, 2.2}})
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
	generation := w.net.put(name, []byte(sealed))
	return map[string]any{"operation": lease["operation"], "outcome": outcome, "speech_seconds": 1.5,
		"object": map[string]any{"uri": "gs://synthetic/" + name, "generation": generation}}
}

func (w *world) tell(r report) {
	code, _ := w.compute(r.path, r.body)
	switch {
	case code == http.StatusOK:
		w.m.Answered(r.piece[0], r.piece[1], r.how, true)
	case code == http.StatusConflict:
		w.m.Late(r.piece[0], r.piece[1])
	case code >= 500: // no answer: the fleet asks again
		r.keep = true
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
