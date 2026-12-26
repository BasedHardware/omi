package apidreplay

import (
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const chatExecution = "72ccb916-8dd6-412f-ae64-f2043b4db67f"
const chatKey = ":desktop_chat_completions:" + chatExecution

type chatVector struct {
	Path    string                     `json:"path"`
	Pin     string                     `json:"pin"`
	Query   string                     `json:"query"`
	Stop    bool                       `json:"stop"`
	Redis   map[string]string          `json:"redis"`
	Wires   []int                      `json:"wires"`
	Direct  bool                       `json:"direct"`
	More    []int                      `json:"more"`
	Name    string                     `json:"name"`
	Headers [][2]string                `json:"headers"`
	Body    json.RawMessage            `json:"body"`
	Seed    map[string]json.RawMessage `json:"seed"`
	Count   int                        `json:"count"`
	Status  int                        `json:"status"`
	Wire    int                        `json:"wire"`
	Result  int                        `json:"result"`
	Calls   int                        `json:"calls"`
	Down    bool                       `json:"down"`
}

type chatCases struct {
	Rows    []chatVector        `json:"rows"`
	Wires   []string            `json:"wires"`
	Calls   [][]json.RawMessage `json:"calls"`
	Results []outcome           `json:"results"`
}

func recordedChat(t *testing.T, name string, count int) chatCases {
	t.Helper()
	var v chatCases
	readDesktopRecording(t, "chatextras/testdata/"+name, &v)
	if len(v.Rows) != count {
		t.Fatalf("cases %d, want %d", len(v.Rows), count)
	}
	return v
}

func readDesktopRecording(t *testing.T, name string, out any) {
	t.Helper()
	data, err := os.ReadFile("../../internal/api/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var packed struct {
		Encoding string `json:"encoding"`
		Data     string `json:"data"`
	}
	if err = json.Unmarshal(data, &packed); err != nil || packed.Encoding != "gzip+base64" {
		t.Fatal("invalid recording")
	}
	reader, err := gzip.NewReader(base64.NewDecoder(base64.StdEncoding, strings.NewReader(packed.Data)))
	if err != nil {
		t.Fatal(err)
	}
	if err = json.NewDecoder(reader).Decode(out); err != nil {
		t.Fatal(err)
	}
	if err = reader.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestDesktopChat(t *testing.T)   { replayDesktopProvider(t, recordedChat(t, "chat", 192)) }
func TestDesktopGemini(t *testing.T) { replayDesktopProvider(t, recordedChat(t, "gemini", 154)) }
func replayDesktopProvider(t *testing.T, v chatCases) {
	t.Helper()
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing emulator")
	}
	redis := redistest.Open(t, os.Getenv)

	for _, row := range v.Rows {
		t.Run(row.Name, func(t *testing.T) {
			c := parityCase{Then: &v.Results[row.Result]}
			c.Given.Clock = time.UnixMilli(1767323045125).UTC()
			c.Given.RedisDown = row.Down
			c.Given.Firestore = row.Seed
			c.Given.Variables = map[string]string{"owner": caseUID}
			if row.Count > 0 {
				c.Given.Redis = map[string]string{"rl:desktop_chat:" + caseUID: strconv.Itoa(row.Count)}
			}
			c.When.Method = "POST"
			c.When.Path = "/v2/chat/completions"
			if row.Path != "" {
				c.When.Path = row.Path
				c.Given.Redis = row.Redis
				if key, value, ok := strings.Cut(row.Query, "="); ok {
					c.When.Query = [][2]string{{key, value}}
				}
			}
			c.When.Headers = row.Headers
			if string(row.Body) != "null" {
				c.When.JSON = row.Body
			}
			replayOne(t, "", host, redis, []byte(compact(t, c)), v.mount(row), nil)
		})
	}
}

func (v chatCases) mount(row chatVector) build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		expected := v.Calls[row.Calls]
		var calls atomic.Int32
		var warm atomic.Int32
		stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if warm.Add(-1) >= 0 {
				w.WriteHeader(http.StatusBadGateway)
				return
			}
			index := int(calls.Add(1)) - 1
			valid := r.URL.RequestURI() == "/v1/chat/completions"
			if row.Direct {
				valid = r.Host == "api.anthropic.com" && r.URL.RequestURI() == "/v1/messages"
			}
			if row.Path != "" {
				valid = true
			}
			if index >= len(expected) || r.Method != http.MethodPost || !valid {
				t.Error("unexpected gateway call")
				w.WriteHeader(http.StatusInternalServerError)
				return
			}
			var body any
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
				t.Error(err)
			}
			headers := map[string]string{}
			for k := range r.Header {
				name := strings.ToLower(k)
				if strings.HasPrefix(name, "x-omi-") || name == "authorization" || name == "content-type" || name == "x-api-key" || name == "anthropic-version" {
					headers[name] = r.Header.Get(k)
				}
			}
			got := map[string]any{"body": body, "headers": headers}
			if row.Path != "" {
				got["path"] = r.URL.RequestURI()
			}
			want := normal(t, json.RawMessage(renameOwner(expected[index], e.Variables["owner"])))
			if !same(t, got, want) {
				t.Errorf("gateway %s, Python %s", compact(t, got), compact(t, want))
			}
			wire := row.Wire
			if row.Path != "" {
				wire = row.Wires[index]
			}
			if index > 0 && index <= len(row.More) {
				wire = row.More[index-1]
			}
			w.WriteHeader(row.Status)
			if _, err := w.Write([]byte(v.Wires[wire])); err != nil {
				t.Error(err)
			}
		}))
		t.Cleanup(func() {
			stub.Close()
			if int(calls.Load()) != len(expected) {
				t.Errorf("calls %d, Python %d", calls.Load(), len(expected))
			}
		})
		gateway, err := chatextrasstore.NewChatGateway(stub.URL, "local-chat", clock.System{})
		if err != nil {
			t.Fatal(err)
		}
		if strings.HasSuffix(row.Name, "circuit") {
			warm.Store(2)
			for range 2 {
				if err := gateway.Run(t.Context(), apitest.CallForTest(t, "warmup"), chatextras.GatewayRequest{}, nil, nil); err == nil {
					t.Fatal("accepted bad gateway")
				}
			}
			if warm.Load() != 0 {
				t.Fatal("wrong failure threshold")
			}
		}
		store := &chatextrasstore.Store{DB: e.Docs, Redis: e.Redis, Clock: e.Clock}
		if row.Path != "" {
			accounts := chatextrasstore.GeminiStore{Store: store, Project: e.Variables["owner"]}
			return chatextras.Gemini{Store: accounts, Provider: gateway, Pin: row.Pin, Stopped: row.Stop, BYOK: userstail.BYOKHeaders()}.Unit()
		}
		quota := chatextrasstore.DesktopQuota{Reader: usagequotastore.New(e.Docs, e.Clock)}
		var backend chatextras.Gateway = gateway
		if row.Direct {
			target, e2 := url.Parse(stub.URL)
			if e2 != nil {
				t.Fatal(e2)
			}
			backend = chatextrasstore.Messages{Key: "local-chat", Clock: e.Clock, Transport: localEvidence{target}}
		}
		return chatextras.ManagedChat{Store: store, Gateway: backend, Clock: e.Clock, Direct: row.Direct, Billing: quota, NewID: func() (string, error) { return chatExecution, nil }, BYOK: userstail.BYOKHeaders()}.Unit()
	}
}
