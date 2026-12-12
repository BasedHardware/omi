package transcribehttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"mime/multipart"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

const (
	base           = "/v3/speech-profile"
	upload         = "/v3/upload-audio"
	status         = base + "/status"
	durationSuffix = ":speech_profile_duration"
)

func TestRoutes(t *testing.T) {
	m := &media{}
	u, err := Unit(Ports{Audio: m, Storage: m, Records: func(context.Context, apix.Call) Records { t.Fatal("unexpected records"); return nil }})
	if err != nil {
		t.Fatal(err)
	}
	expected := map[string]apix.Effect{
		"GET " + base: apix.EffectPureRead, "GET " + base + "/stt-availability": apix.EffectPureRead,
		"GET /v4/speech-profile": apix.EffectReadWithCache, "GET " + status: apix.EffectReadWithCache,
		"GET " + expand: apix.EffectReadWithCache, "DELETE " + expand: apix.EffectMutation, "POST " + upload: apix.EffectMutation,
	}
	for _, route := range u.Routes {
		key := route.Method + " " + route.Pattern
		if route.Policy.Effect != expected[key] || route.Policy.Deletion != apix.GateEnforced || !slices.Equal(route.Policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) {
			t.Fatal(key)
		}
		delete(expected, key)
		if route.Pattern == base {
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "tenant"}})
			out, e := route.Handle(t.Context(), call, apix.Input{})
			if e != nil || !equalJSON(out.Body, object{"has_profile": false}) {
				t.Fatal(out, e)
			}
		}
	}
	if len(expected) != 0 {
		t.Fatal(expected)
	}
}

func (f *fixture) request(t *testing.T, method, path string, want int, body string) {
	t.Helper()
	var data bytes.Buffer
	var content string
	if method == "POST" && path == upload {
		writer := multipart.NewWriter(&data)
		part, err := writer.CreateFormFile("file", "../../ignored.wav")
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write([]byte("input")); err != nil {
			t.Fatal(err)
		}
		if err = writer.Close(); err != nil {
			t.Fatal(err)
		}
		content = writer.FormDataContentType()
	}
	req := httptest.NewRequestWithContext(t.Context(), method, path, &data)
	if content != "" {
		req.Header.Set("Content-Type", content)
	}
	if f.uid != "" {
		req.Header.Set("Authorization", apitest.Bearer(f.uid))
	}
	w := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(w, req)
	if w.Code != want {
		t.Fatalf("%s %s got %d %s want %d", method, path, w.Code, w.Body, want)
	}
	if body == "" {
		return
	}
	var got, expected any
	if json.Unmarshal(w.Body.Bytes(), &got) != nil || json.Unmarshal([]byte(body), &expected) != nil || !equalJSON(got, expected) {
		t.Fatalf("%s %s got %s want %s", method, path, w.Body, body)
	}
}

func (f *fixture) seed(t *testing.T, path string, row object) {
	t.Helper()
	if _, err := f.db.Raw.Doc("users/"+f.uid+path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func (f *fixture) row(t *testing.T, path string) object {
	t.Helper()
	doc, err := f.db.Raw.Doc("users/" + f.uid + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return doc.Data()
}

func TestReads(t *testing.T) {
	f := setup(t)
	f.redis("SET", "users:"+f.uid+durationSuffix, "42.25")
	main := f.uid + "/speech_profile.wav"
	f.redis("SET", "urls:"+main, "cached")
	f.request(t, "GET", base, 200, `{"has_profile":false}`)
	f.request(t, "GET", "/v4/speech-profile", 200, `{"url":null}`)
	f.request(t, "GET", expand, 200, `[]`)
	f.request(t, "GET", status, 200, `{"has_profile":false,"duration_seconds":0,"sample_count":0,"url":null}`)
	f.request(t, "GET", base+"/stt-availability", 200, `{"available":true}`)
	f.down = true
	f.request(t, "GET", base+"/stt-availability", 200, `{"available":false}`)
	extra := f.uid + "/additional_profile_recordings/m_segment_1.wav"
	person := f.uid + "/people_profiles/null/p.wav"
	f.paths = []string{extra, person, "foreign/additional_profile_recordings/q.wav"}
	f.exists = true
	f.request(t, "GET", base, 200, `{"has_profile":true}`)
	f.request(t, "GET", status, 200, `{"has_profile":true,"duration_seconds":42.25,"sample_count":1,"url":"cached"}`)
	f.request(t, "GET", expand, 200, `["signed/`+extra+`"]`)
	f.request(t, "GET", expand+"?person_id=null", 200, `["signed/`+person+`"]`)
	if f.signed != 2 || f.redis("GET", "urls:"+extra) != "signed/"+extra {
		t.Fatal("unexpected URL cache")
	}
	f.redis("DEL", "urls:"+main)
	f.request(t, "GET", "/v4/speech-profile", 200, `{"url":"signed/`+main+`"}`)
	f.request(t, "GET", "/v4/speech-profile", 200, `{"url":"signed/`+main+`"}`)
	if ttl := f.ttl("urls:" + main); ttl < 3500 || ttl > 3599 {
		t.Fatal(ttl)
	}
	if f.signed != 3 {
		t.Fatal("cache miss")
	}
}

func TestUpload(t *testing.T) {
	f := setup(t)
	f.seed(t, "", object{"name": "kept"})
	main := f.uid + "/speech_profile.wav"
	f.redis("SET", "urls:"+main, "previous")
	f.request(t, "POST", upload, 200, `{"url":"public/`+main+`"}`)
	if ttl := f.ttl("users:" + f.uid + durationSuffix); ttl != -1 {
		t.Fatal(ttl)
	}
	if f.uploadPath != main || f.uploaded != "processed" {
		t.Fatal(f.uploadPath, f.uploaded)
	}
	row := f.row(t, "")
	if row["name"] != "kept" || row["speaker_embedding_updated_at"] == nil || !equalJSON(row["speaker_embedding"], []any{0.5, -0.5}) {
		t.Fatal(row)
	}
	f.request(t, "GET", status, 200, `{"has_profile":true,"duration_seconds":8.75,"sample_count":0,"url":"previous"}`)
	f.seconds, f.duration = 180, 0
	f.request(t, "POST", upload, 200, `{"url":"public/`+main+`"}`)
	if f.redis("GET", "users:"+f.uid+durationSuffix) != "0" {
		t.Fatal("zero duration")
	}
}

func TestValidation(t *testing.T) {
	f := setup(t)
	f.request(t, "POST", upload+"?missing", 422, `{"detail":[{"type":"missing","loc":["body","file"],"msg":"Field required","input":null}]}`)
	f.decodeErr = errors.New("wav")
	f.request(t, "POST", upload, 400, `{"detail":"Invalid audio file: must be a valid 16kHz WAV."}`)
	f.decodeErr = nil
	f.rate = 8000
	f.request(t, "POST", upload, 400, `{"detail":"Invalid codec, must be opus 16khz."}`)
	f.rate = 16000
	for _, n := range []float64{4.99, 180.01} {
		f.seconds = n
		f.request(t, "POST", upload, 400, `{"detail":"Audio duration is invalid (must be 5-180 seconds)"}`)
	}
	f.seconds, f.empty = 60, true
	f.request(t, "POST", upload, 400, `{"detail":"Audio is empty"}`)
	f.empty = false
	f.extractErr = errors.New("model")
	f.request(t, "POST", upload, 503, `{"detail":"Failed to extract speaker embedding"}`)
	f.extractErr = nil
	f.request(t, "POST", upload, 503, `{"detail":"Failed to store speaker embedding"}`)
	if f.uploadPath != "" || f.db.Exists(t, "users/"+f.uid) {
		t.Fatal("unexpected write")
	}
	f.seed(t, "", object{"name": "test"})
	f.uploadErr = errors.New("bucket")
	key := "users:" + f.uid + durationSuffix
	f.redis("SET", key, "17")
	f.request(t, "POST", upload, 500, "")
	if f.redis("GET", key) != "17" || f.row(t, "")["speaker_embedding"] == nil {
		t.Fatal("partial failure order")
	}
}

func TestDelete(t *testing.T) {
	f := setup(t)
	f.request(t, "DELETE", expand, 422, `{"detail":[{"type":"missing","loc":["query","memory_id"],"msg":"Field required","input":null},{"type":"missing","loc":["query","segment_idx"],"msg":"Field required","input":null}]}`)
	f.request(t, "DELETE", expand+"?memory_id=m&segment_idx=x", 422, `{"detail":[{"type":"int_parsing","loc":["query","segment_idx"],"msg":"Input should be a valid integer, unable to parse string as an integer","input":"x"}]}`)
	q := expand + "?memory_id=m&segment_idx=2&segment_idx=-1.0"
	path := f.uid + "/additional_profile_recordings/m_segment_-1.wav"
	f.redis("SET", "urls:"+path, "cached")
	f.request(t, "DELETE", q+"&person_id=null", 200, `{"status":"ok"}`)
	if !slices.Equal(f.deleted, []string{path}) || f.redis("GET", "urls:"+path) != "cached" {
		t.Fatal(f.deleted)
	}
	directory := f.uid + "/people_profiles/p/"
	f.seed(t, "/people/p", object{"speech_sample_source": object{"conversation_id": "m", "segment_ids": []string{"s"}}, "speaker_embedding": []float64{1}, "speech_samples": []string{directory + "old.wav", "foreign/other.wav"}})
	f.request(t, "DELETE", q+"&person_id=p", 200, `{"status":"ok"}`)
	if !slices.Equal(f.deleted, []string{path, directory + "m_segment_-1.wav", directory + "old.wav"}) {
		t.Fatal(f.deleted)
	}
	row := f.row(t, "/people/p")
	if row["speaker_embedding"] != nil || row["speech_sample_source"] != nil || row["updated_at"] == nil || !equalJSON(row["speech_samples"], []any{}) || !equalJSON(row["speech_sample_transcripts"], []any{}) {
		t.Fatal(row)
	}
	f.request(t, "DELETE", q+"&person_id=p", 200, `{"status":"ok"}`)
	if f.row(t, "/people_meta/generation")["generation"] != int64(1) {
		t.Fatal("generation")
	}
}

func TestScope(t *testing.T) {
	f := setup(t)
	owner := f.uid
	f.uid = ""
	for _, route := range []string{"GET " + base, "GET " + status, "GET " + expand, "GET /v4/speech-profile", "GET " + base + "/stt-availability", "POST " + upload, "DELETE " + expand} {
		method, path, _ := strings.Cut(route, " ")
		f.request(t, method, path, 401, "")
	}
	f.uid = owner
	f.seed(t, "", object{"name": "owner"})
	f.uid += "other"
	f.request(t, "POST", upload, 503, "")
	f.request(t, "DELETE", expand+"?uid="+owner+"&memory_id=m&segment_idx=0", 200, `{"status":"ok"}`)
	if !slices.Equal(f.deleted, []string{f.uid + "/additional_profile_recordings/m_segment_0.wav"}) {
		t.Fatal(f.deleted)
	}
	f.uid = owner
	if f.row(t, "")["speaker_embedding"] != nil {
		t.Fatal("cross-tenant write")
	}
}

func equalJSON(a, b any) bool {
	left, err := json.Marshal(a)
	if err != nil {
		return false
	}
	right, err := json.Marshal(b)
	return err == nil && bytes.Equal(left, right)
}

func TestPooledDelete(t *testing.T) {
	f := setup(t)
	dir := f.uid + "/people_profiles/p/"
	entry := func(memory string) object {
		return object{"source": object{"conversation_id": memory, "segment_ids": []string{"s"}}, "sample_path": dir + memory, "transcript": memory, "embedding": []float64{0, 3}}
	}
	f.seed(t, "/people/p", object{"person_voice_confirmations": []object{entry("a"), entry("b")}, "speech_samples": []string{dir + "a", dir + "b"}})
	for _, memory := range []string{"unrelated", "a", "b"} {
		f.request(t, "DELETE", expand+"?memory_id="+memory+"&segment_idx=1&person_id=p", 200, `{"status":"ok"}`)
		row := f.row(t, "/people/p")
		switch memory {
		case "unrelated":
			if row["updated_at"] != nil {
				t.Fatal(row)
			}
		case "a":
			if !equalJSON(row["speech_samples"], []string{dir + "b"}) || !equalJSON(row["speaker_embedding"], []int{0, 1}) || !equalJSON(row["speech_sample_transcripts"], []string{"b"}) || row["speech_samples_version"] != int64(3) {
				t.Fatal(row)
			}
		case "b":
			if row["speaker_embedding"] != nil || !equalJSON(row["person_voice_confirmations"], []any{}) {
				t.Fatal(row)
			}
		}
	}
	if f.row(t, "/people_meta/generation")["generation"] != int64(2) {
		t.Fatal("generation")
	}
}

func TestDismissedAndMissing(t *testing.T) {
	f := setup(t)
	f.seed(t, "/people/p", object{"is_dismissed": true, "speech_sample_source": object{"conversation_id": "m", "segment_ids": []string{"s"}}})
	for _, p := range []string{"p", "missing"} {
		f.request(t, "DELETE", expand+"?memory_id=m&segment_idx=1&person_id="+p, 200, `{"status":"ok"}`)
	}
	if f.row(t, "/people/p")["updated_at"] != nil || f.db.Exists(t, "users/"+f.uid+"/people_meta/generation") {
		t.Fatal("unexpected invalidation")
	}
}

func TestMultipart(t *testing.T) {
	for _, tc := range []struct {
		kind, body string
		status     int
	}{
		{"multipart/form-data", "", 400},
		{"multipart/form-data; boundary=a", "--a\r\nContent-Disposition: form-data; name=\"file\"\r\n\r\ntext\r\n--a--\r\n", 422},
		{"multipart/form-data; boundary=a", "--a\r\nContent-Disposition: form-data; name=\"x\"; filename=\"a.wav\"\r\n\r\nx\r\n--a--\r\n", 422},
		{"multipart/form-data; boundary=a", "--a\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\n\r\ntruncated", 400},
	} {
		_, issue := decodeFile(apix.Input{Header: func(string) string { return tc.kind }, Body: []byte(tc.body)})
		if issue == nil || issue.Status != tc.status {
			t.Fatal(issue)
		}
	}
}

func TestPartLimit(t *testing.T) {
	var body bytes.Buffer
	body.Grow(maxPart + 256)
	body.WriteString("--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"f\"\r\n\r\n")
	body.Write(make([]byte, maxPart+1))
	body.WriteString("\r\n--b--\r\n")
	_, issue := decodeFile(apix.Input{Header: func(string) string { return "multipart/form-data; boundary=b" }, Body: body.Bytes()})
	if issue == nil || issue.Status != 400 || issue.Detail != "Part exceeded maximum size of 51200KB." {
		t.Fatal(issue)
	}
}
