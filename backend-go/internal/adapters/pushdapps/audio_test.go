package pushdapps

import (
	"context"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"golang.org/x/oauth2"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const testAudioURL = "https://backend-sync.example/internal/pushd/realtime-audio-bytes"

func audioReply(r *http.Request, status int, body string) *http.Response {
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body)), Header: make(http.Header), Request: r}
}

func TestAudioPostsRawPCMWithOwnerAndRateHeadersAndAccepts202(t *testing.T) {
	t.Parallel()
	var got *http.Request
	var body []byte
	audio := newAudioWithTransport(testAudioURL,
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "dedicated-oidc"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			got = r
			var err error
			if body, err = io.ReadAll(r.Body); err != nil {
				return nil, err
			}
			return audioReply(r, http.StatusAccepted, `{"outcome":"accepted"}`), nil
		}),
	)
	err := audio.Audio(t.Context(), "uid-1", pushd.AudioItem{ConversationID: "card", Kind: pushd.AudioApp, SampleRate: 16000, Data: []byte{1, 2, 3}})
	if err != nil {
		t.Fatal(err)
	}
	if got.Method != http.MethodPost || got.URL.String() != testAudioURL || got.URL.RawQuery != "" {
		t.Fatalf("request = %s %s", got.Method, got.URL)
	}
	for header, want := range map[string]string{
		"Authorization": "Bearer dedicated-oidc", "Content-Type": "application/octet-stream",
		"X-Pushd-Conversation-Id": "Y2FyZA==", audioUIDHeader: "uid-1", audioSampleRateHeader: "16000",
	} {
		if v := got.Header.Get(header); v != want {
			t.Errorf("%s = %q, want %q", header, v, want)
		}
	}
	if string(body) != "\x01\x02\x03" {
		t.Fatalf("body = %v, want the raw PCM", body)
	}
}

func TestAudioNon202IsAnErrorAfterExactlyOneRequest(t *testing.T) {
	t.Parallel()
	for _, status := range []int{http.StatusOK, http.StatusServiceUnavailable, http.StatusGatewayTimeout, http.StatusInternalServerError} {
		calls := 0
		audio := newAudioWithTransport(testAudioURL,
			oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "token"}), time.Second,
			roundTripFunc(func(r *http.Request) (*http.Response, error) {
				calls++
				return audioReply(r, status, `{"outcome":"accepted"}`), nil
			}),
		)
		err := audio.Audio(t.Context(), "uid-1", pushd.AudioItem{ConversationID: "card", Kind: pushd.AudioApp, SampleRate: 8000, Data: []byte{1}})
		if err == nil || calls != 1 {
			t.Errorf("status %d: err=%v calls=%d, want an error after one request and no retry", status, err, calls)
		}
	}
}

func TestAudioRefusesInvalidBatchesBeforeSending(t *testing.T) {
	t.Parallel()
	calls := 0
	audio := newAudioWithTransport(testAudioURL,
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "token"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			calls++
			return audioReply(r, http.StatusAccepted, `{"outcome":"accepted"}`), nil
		}),
	)
	for name, call := range map[string]struct {
		uid  string
		item pushd.AudioItem
	}{
		"no recording": {"uid-1", pushd.AudioItem{SampleRate: 8000, Data: []byte{1}}},
		"no uid":       {"", pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: []byte{1}}},
		"no rate":      {"uid-1", pushd.AudioItem{ConversationID: "card", Data: []byte{1}}},
		"high rate":    {"uid-1", pushd.AudioItem{ConversationID: "card", SampleRate: pushd.MaxSampleRate + 1, Data: []byte{1}}},
		"no audio":     {"uid-1", pushd.AudioItem{ConversationID: "card", SampleRate: 8000}},
		"over limit":   {"uid-1", pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: make([]byte, maxRequestBodyBytes+1)}},
	} {
		if err := audio.Audio(t.Context(), call.uid, call.item); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	if calls != 0 {
		t.Fatalf("calls = %d, want refusal before send", calls)
	}
}

func TestAudioURLIsTheSiblingRouteAndNewAudioRejectsAnyOther(t *testing.T) {
	t.Parallel()
	if got := AudioURL("https://backend-sync.example/internal/pushd/realtime-integrations"); got != testAudioURL {
		t.Fatalf("AudioURL = %q", got)
	}
	for _, target := range []string{
		"http://backend-sync.example/internal/pushd/realtime-audio-bytes",
		"https://backend-sync.example/internal/pushd/realtime-integrations",
		AudioURL("https://backend-sync.example/other"),
		testAudioURL + "?uid=1",
	} {
		if _, err := NewAudio(context.Background(), Config{URL: target, Audience: "audience"}); err == nil {
			t.Errorf("accepted endpoint %q", target)
		}
	}
}
