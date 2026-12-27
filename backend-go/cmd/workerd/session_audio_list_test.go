package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func testAudioExclusions() sessionstore.AudioLeaveOut {
	sum := sha256.Sum256([]byte("other-owner"))
	return sessionstore.AudioLeaveOut{Owners: [][]byte{sum[:]}}
}

func audioEntry(tag, key string) string { return fmt.Sprintf("%s:%x", tag, sha256.Sum256([]byte(key))) }

func audioFile(now time.Time, entries ...string) string {
	body := strings.Join(entries, "\n") + "\n"
	return fmt.Sprintf("# version=1 generated_at=%s count=%d body_sha256=%x\n%sEND\n", now.UTC().Format(time.RFC3339Nano), len(entries), sha256.Sum256([]byte(body)), body)
}

func replaceAudioFile(t *testing.T, path, data string) {
	t.Helper()
	if err := os.WriteFile(path+".new", []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(path+".new", path); err != nil {
		t.Fatal(err)
	}
}

func testAudioList(t *testing.T, now time.Time) *audioList {
	t.Helper()
	path := filepath.Join(t.TempDir(), "entries")
	replaceAudioFile(t, path, audioFile(now, audioEntry("u", "other-owner")))
	return newAudioList(prometheus.NewRegistry(), path, clock.Fixed{T: now}.Now)
}

func TestAudioListFormat(t *testing.T) {
	now := time.Now().UTC()
	entry := audioEntry("r", "owner/session")
	valid := audioFile(now, entry)
	for name, data := range map[string]string{
		"empty": "", "zero": audioFile(now), "cut": valid[:len(valid)-8], "no end": strings.TrimSuffix(valid, "END\n"),
		"trailing": valid + "extra", "count": strings.Replace(valid, "count=1", "count=2", 1),
		"checksum":  strings.Replace(valid, entry, audioEntry("r", "other"), 1),
		"version":   strings.Replace(valid, "version=1", "version=2", 1),
		"duplicate": audioFile(now, entry, entry), "tag": audioFile(now, "x"+entry[1:]),
		"upper": audioFile(now, "u:"+strings.Repeat("A", 64)), "short": audioFile(now, entry[:65]),
		"future": audioFile(now.Add(5*time.Minute+time.Second), entry), "stale": audioFile(now.Add(-36*time.Hour-time.Second), entry),
		"oversize": valid + strings.Repeat("x", maxAudioListBytes),
	} {
		if _, _, reason := parseAudioList([]byte(data), now); reason == "" {
			t.Errorf("accepted %s", name)
		}
	}
	for _, age := range []time.Duration{-5 * time.Minute, 36 * time.Hour} {
		if _, _, reason := parseAudioList([]byte(valid), now.Add(age)); reason != "" {
			t.Fatal(reason)
		}
	}
}

type listedSaver struct {
	sessionAudioFixture
	list *audioList
	reg  *prometheus.Registry
	key  []byte
}

func newListedSaver(t *testing.T) listedSaver {
	t.Helper()
	f := newSessionAudioFixture(t)
	f.s.AudioPull = true
	reg := prometheus.NewRegistry()
	list := newAudioList(reg, filepath.Join(t.TempDir(), "entries"), clock.Fixed{T: f.now}.Now)
	key := []byte(strings.Repeat("s", 32))
	f.mux = http.NewServeMux()
	sessionHTTP{store: f.s, queue: f.q, secret: []byte(strings.Repeat("e", 32)), clock: clock.Fixed{T: f.now}, saverKey: key, pullAudio: true, audioList: list}.mount(f.mux)
	return listedSaver{f, list, reg, key}
}

func (s listedSaver) claim(limit, status int) []string {
	s.t.Helper()
	w := audioRequest(s.mux, s.key, "POST", sessionAudioClaimPath, ":"+strconv.FormatInt(s.now.Unix()+30, 10), fmt.Sprintf(`{"limit":%d}`, limit))
	if w.Code != status {
		s.t.Fatal(w.Code)
	}
	if status != 200 {
		if strings.Count(w.Body.String(), "version") != 1 {
			s.t.Fatal("a refused claim went on: ", w.Body)
		}
		return nil
	}
	var reply struct {
		Sessions []struct {
			Session string `json:"session"`
		} `json:"sessions"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil {
		s.t.Fatal(err)
	}
	var ids []string
	for _, c := range reply.Sessions {
		ids = append(ids, c.Session)
	}
	return ids
}

// A claim takes copies about to expire first, then new recordings, then the longest owed. None passes the list.
func TestAudioListEverySelection(t *testing.T) {
	for name, uploaded := range map[string]time.Duration{"expiring": -30 * 24 * time.Hour, "fresh and oldest": 0} {
		t.Run(name, func(t *testing.T) { checkListedSelection(t, uploaded) })
	}
}

func checkListedSelection(t *testing.T, uploaded time.Duration) {
	t.Helper()
	s := newListedSaver(t)
	for _, id := range []string{"recent", "old", "session", "alias", "refused", "allowed", "another"} {
		uid := "owner"
		if id == "recent" || id == "old" {
			uid = "excluded"
		}
		if id == "refused" {
			uid = "refused"
		}
		s.seed(uid, id, "conv-"+id, 1)
	}
	s.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", s.now.Add(-48*time.Hour))
	s.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id IN ('recent','session','allowed')", s.now)
	s.exec("UPDATE sessions SET conversation_id=NULL WHERE session_id IN ('session','another')")
	s.exec("UPDATE session_chunks SET received_at=$1", s.now.Add(uploaded))
	s.exec("INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'token',true,false)")
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "excluded"), audioEntry("r", "owner/session"), audioEntry("r", "owner/conv-alias")))
	ids := s.claim(4, 200)
	slices.Sort(ids)
	if got := strings.Join(ids, " "); got != "allowed another" {
		t.Fatalf("claimed %q", got)
	}
	var leased int
	if err := s.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at>$1", s.now).Scan(&leased); err != nil || leased != 2 {
		t.Fatal(leased, err)
	}
}

func TestAudioListRefresh(t *testing.T) {
	s := newListedSaver(t)
	for _, id := range []string{"a", "b", "c"} {
		s.seed("owner", id, id, 1)
	}
	s.exec("UPDATE sessions SET audio_retry_at=$1", s.now)
	path := s.list.path
	s.list.path = ""
	s.claim(1, 503)
	s.list.path = path
	s.claim(1, 503)
	old := audioFile(s.now.Add(-12*time.Hour), audioEntry("r", "owner/b"), audioEntry("r", "owner/c"))
	replaceAudioFile(t, path, old)
	if !strings.Contains(scrape(t, metricsHandler(s.reg)), "omi_go_batch_audio_leave_out_age_seconds 43200") {
		t.Fatal("age before first claim")
	}
	if got := strings.Join(s.claim(3, 200), " "); got != "a" {
		t.Fatal(got)
	}
	replaceAudioFile(t, path, audioFile(s.now, audioEntry("r", "owner/c")))
	if got := strings.Join(s.claim(3, 200), " "); got != "b" {
		t.Fatal(got)
	}
	if !strings.Contains(scrape(t, metricsHandler(s.reg)), "omi_go_batch_audio_leave_out_lines 1") {
		t.Fatal("refresh not counted")
	}
	replaceAudioFile(t, path, old[:len(old)-8])
	s.claim(3, 503)
	body := scrape(t, metricsHandler(s.reg))
	if !strings.Contains(body, `omi_go_batch_audio_claim_refused_total{reason="format"} 1`) || !strings.Contains(body, "omi_go_batch_audio_leave_out_lines 0") {
		t.Fatal("invalid list metrics")
	}
	replaceAudioFile(t, path, audioFile(s.now.Add(-37*time.Hour), audioEntry("u", "other")))
	s.claim(3, 503)
	replaceAudioFile(t, path, audioFile(s.now, audioEntry("u", "other")))
	if got := strings.Join(s.claim(3, 200), " "); got != "c" {
		t.Fatal(got)
	}
}

func TestAudioListedAfterClaim(t *testing.T) {
	for _, entry := range []string{audioEntry("u", "owner"), audioEntry("r", "owner/bss_a"), audioEntry("r", "owner/conv")} {
		s := newListedSaver(t)
		s.seed("owner", "bss_a", "conv", 1)
		s.exec("UPDATE sessions SET audio_retry_at=$1", s.now)
		s.s.Audio = audioOffer(func(_ queue.Admitting, _ sessionstore.AudioTarget) { t.Fatal("offered listed audio") })
		replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other")))
		if len(s.claim(1, 200)) != 1 {
			t.Fatal("claim")
		}
		replaceAudioFile(t, s.list.path, audioFile(s.now, entry))
		const request = `{"session":"bss_a"}`
		for _, key := range [][]byte{s.key, []byte(strings.Repeat("e", 32))} {
			w := audioRequest(s.mux, key, "POST", sessionAudioPath, base64.RawURLEncoding.EncodeToString([]byte("owner"))+":"+strconv.FormatInt(s.now.Unix()+30, 10), request)
			var page audioReply
			if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &page) != nil || !page.Gone || len(page.Chunks) != 0 {
				t.Fatal("listed page")
			}
		}
		for _, body := range []string{`{"session":"bss_a","hand_back":true}`, `{"session":"bss_a","finished":true}`} {
			if code, reply := s.call("owner", sessionAudioSavedPath, body); code != 200 || reply.Saved {
				t.Fatal(code, reply)
			}
		}
		if retry := s.slot(); retry == nil || !retry.Equal(s.now.Add(sessionstore.AudioRetry)) {
			t.Fatal("changed lease")
		}
	}
}

// A phone sends its audio again also where the list was never installed. Any other fault of the list, and a missing one
// while the saver may claim, is refused by name: the caller then knows that nothing was recorded.
func TestAudioListNeverInstalled(t *testing.T) {
	s := newListedSaver(t)
	s.seed("owner", "bss_a", "conv", 1)
	edge := []byte(strings.Repeat("e", 32))
	off := http.NewServeMux()
	sessionHTTP{store: s.s, queue: s.q, secret: edge, clock: clock.Fixed{T: s.now}, saverKey: s.key, audioList: s.list}.mount(off)
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner")) + ":" + strconv.FormatInt(s.now.Unix()+30, 10)
	check := func(mux *http.ServeMux, status int, tag string) {
		t.Helper()
		for _, path := range []string{sessionAudioPath, sessionAudioSavedPath} {
			w := audioRequest(mux, edge, "POST", path, subject, `{"session":"bss_a"}`)
			if got := w.Header().Get("X-Omi-Session-Rejection"); w.Code != status || got != tag {
				t.Fatal(path, w.Code, got)
			}
		}
	}
	check(off, 200, "")
	check(s.mux, 503, "leave_out")
	replaceAudioFile(t, s.list.path, "damaged")
	check(off, 503, "leave_out")
	replaceAudioFile(t, s.list.path, audioFile(s.now.Add(-37*time.Hour), audioEntry("u", "other")))
	check(off, 503, "leave_out")
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other")))
	check(off, 200, "")
	check(s.mux, 200, "")
}
