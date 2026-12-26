package apidreplay

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type speechRow struct {
	Name    string                     `json:"name"`
	Body    any                        `json:"body"`
	Docs    map[string]json.RawMessage `json:"docs"`
	NoAuth  bool                       `json:"noauth"`
	NoKey   bool                       `json:"nokey"`
	Down    bool                       `json:"down"`
	Legacy  bool                       `json:"legacy"`
	Invalid bool                       `json:"invalid"`
	Burst   int                        `json:"burst"`
	Expired bool                       `json:"expired"`
	Chars   int                        `json:"chars"`
	Call    int                        `json:"call"`
	Reply   int                        `json:"reply"`
	Result  int                        `json:"result"`
}

type speechResult struct {
	outcome
	Burst int64               `json:"burst"`
	Last  int64               `json:"last"`
	TTL   int64               `json:"ttl"`
	Daily map[string][2]int64 `json:"daily"`
}

type speechCases struct {
	Rows    []speechRow        `json:"rows"`
	Results []speechResult     `json:"results"`
	Calls   [][]realtimeEffect `json:"calls"`
	Replies []struct {
		Status int    `json:"status"`
		Wire   string `json:"wire"`
	} `json:"replies"`
}

func (row speechRow) expand(t *testing.T, result speechResult, uid string) []byte {
	t.Helper()
	c := parityCase{Then: &result.outcome}
	c.Given.Clock = time.UnixMilli(1767323045125).UTC()
	c.Given.RedisDown = row.Down
	c.Given.Firestore = row.Docs
	c.When.Method = "POST"
	c.When.Path = "/v1/tts/synthesize"
	if !row.NoAuth {
		c.When.Headers = [][2]string{{"Authorization", "Bearer " + apitest.TestAdminKey + caseUID}}
	}
	if fields, ok := row.Body.(map[string]any); ok {
		for k, value := range fields {
			if repeated, valid := value.(map[string]any); valid {
				char, isChar := repeated["char"].(string)
				n, isNum := repeated["repeat"].(float64)
				if !isChar || !isNum {
					t.Fatal("invalid repeat")
				}
				fields[k] = strings.Repeat(char, int(n))
			}
		}
	}
	if row.Body != nil {
		c.When.JSON = json.RawMessage(compact(t, row.Body))
	}
	return renameOwner([]byte(compact(t, c)), uid)
}

func (row speechRow) mount(rt http.RoundTripper) build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		prefs, err := voiceproxystore.NewVoicePrefs(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		provider, key := "gemini", "test-gemini"
		if row.Legacy {
			provider, key = "legacy", "test-openai"
		}
		if row.NoKey {
			key = ""
		}
		if row.Invalid {
			provider = "bad"
		}
		speech := voiceproxystore.NewSpeech(prefs, e.Redis, e.Clock, row.Legacy, key, rt)
		return voiceproxy.Synthesis(prefs, speech, provider, userstail.BYOKHeaders())
	}
}

func TestDesktopSpeech(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	rdb := redistest.Open(t, os.Getenv)
	data, err := os.ReadFile("../../internal/api/voiceproxy/testdata/speech.json")
	if err != nil {
		t.Fatal(err)
	}
	var v speechCases
	if err = json.Unmarshal(data, &v); err != nil || len(v.Rows) != 54 {
		t.Fatalf("vectors %d: %v", len(v.Rows), err)
	}
	for _, row := range v.Rows {
		t.Run(row.Name, func(t *testing.T) {
			// The sorted-set scores and expiries are checked separately from the generic key diff.
			uid := redistest.Unique(t, "speech-")
			defer deleteOwnerKeys(t, rdb, uid)
			result := v.Results[row.Result]
			do := func(args ...string) redisx.Value {
				reply, cmdErr := rdb.Do(t.Context(), args...)
				if cmdErr != nil {
					t.Fatal(cmdErr)
				}
				return reply
			}
			burst := "tts:burst:" + uid
			score := "1767323045124"
			if row.Expired {
				score = "1767322985125"
			}
			for i := range row.Burst {
				do("ZADD", burst, score, strconv.Itoa(i))
			}
			if row.Chars > 0 {
				do("SET", "tts:chars:"+uid+":20260102", strconv.Itoa(row.Chars))
			}
			reply := v.Replies[row.Reply]
			wire := strings.ReplaceAll(reply.Wire, "$silence", base64.StdEncoding.EncodeToString(make([]byte, 960)))
			if _, played := result.Body.(string); played && strings.Contains(wire, "inlineData") {
				result.Body = localMP3(t, wire)
			}
			rt := desktopProvider(t, v.Calls[row.Call], reply.Status, wire)
			replayOne(t, "", host, rdb, row.expand(t, result, uid), row.mount(rt), nil)
			result.check(t, uid, do)
		})
	}
}

func (result speechResult) check(t *testing.T, uid string, do func(...string) redisx.Value) {
	t.Helper()
	ttl := func(key string, want int64) {
		got := do("TTL", key).Int
		if got != want && (want <= 0 || got < want-2 || got >= want) {
			t.Errorf("ttl %s = %d, want %d", key, got, want)
		}
	}
	burst := "tts:burst:" + uid
	ttl(burst, result.TTL)
	if got := do("ZCARD", burst).Int; got != result.Burst {
		t.Errorf("burst %d want %d", got, result.Burst)
	}
	if result.Burst > 0 {
		items := do("ZRANGE", burst, "-1", "-1", "WITHSCORES").Items
		if len(items) != 2 || items[1].Str != strconv.FormatInt(result.Last, 10) {
			t.Errorf("last score %v", items)
		}
	}
	for _, date := range []string{"20260101", "20260102"} {
		key := "tts:chars:" + uid + ":" + date
		value := do("GET", key)
		want, ok := result.Daily["tts:chars:"+caseUID+":"+date]
		if ok == value.Nil || ok && value.Str != strconv.FormatInt(want[0], 10) {
			t.Errorf("daily %s = %v want %v", key, value, want)
		}
		if ok {
			ttl(key, want[1])
		}
	}
}

var wirePCM = regexp.MustCompile(`"data":"([^"]+)"`)

// localMP3 is the hash of this machine's MP3 of the streamed samples: the recorded bytes depend on the ffmpeg version.
func localMP3(t *testing.T, wire string) string {
	t.Helper()
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("no ffmpeg")
	}
	var pcm []byte
	for _, part := range wirePCM.FindAllStringSubmatch(wire, -1) {
		raw, err := base64.StdEncoding.DecodeString(part[1])
		if err != nil {
			t.Fatal(err)
		}
		pcm = append(pcm, raw...)
	}
	cmd := exec.CommandContext(t.Context(), "ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "pipe:0", "-codec:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "pipe:1")
	cmd.Stdin = bytes.NewReader(pcm)
	mp3, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	return hashHex(string(mp3))
}
