package rules

import (
	"encoding/json"
	"os"
	"strconv"
	"testing"
	"time"
)

// pythonVectors is written by backend-go/parity/go_port_vectors/gateway_http/gen_rule_vectors.py
// from the Python gateway's own functions. Nothing in it is typed by hand.
type pythonVectors struct {
	Auth []struct {
		Headers map[string]string `json:"headers"`
		Result  struct {
			Status         int     `json:"status"`
			Detail         string  `json:"detail"`
			Name           string  `json:"name"`
			UserUID        *string `json:"user_uid"`
			TenantID       *string `json:"tenant_id"`
			UsageFeature   *string `json:"usage_feature"`
			AppPlatform    *string `json:"app_platform"`
			ProductLane    *string `json:"product_lane"`
			ClientPlatform *string `json:"client_platform"`
		} `json:"result"`
	} `json:"auth"`
	Backoff []struct {
		Attempt     int      `json:"attempt"`
		RetryAfter  *float64 `json:"retry_after"`
		Remaining   float64  `json:"remaining"`
		Jitter      float64  `json:"jitter"`
		DelayMicros int64    `json:"delay_micros"`
	} `json:"backoff"`
	Canonical []struct {
		Body         string            `json:"body"`
		Source       string            `json:"source"`
		Forwarded    map[string]string `json:"forwarded"`
		Canonical    *string           `json:"canonical"`
		NotKeyable   bool              `json:"not_keyable"`
		ResponseBody *string           `json:"response_body"`
	} `json:"canonical"`
	Errors []struct {
		Status            int      `json:"status"`
		BYOK              bool     `json:"byok"`
		Body              string   `json:"body"`
		RetryAfter        *string  `json:"retry_after"`
		Class             string   `json:"class"`
		Rejection         string   `json:"rejection"`
		RetryAfterSeconds *float64 `json:"retry_after_seconds"`
		HTTPStatus        int      `json:"http_status"`
		ResponseBody      string   `json:"response_body"`
	} `json:"errors"`
	RequestIDs []struct {
		Header   string `json:"header"`
		Accepted bool   `json:"accepted"`
	} `json:"request_ids"`
	Scopes []struct {
		Environment string  `json:"environment"`
		Caller      string  `json:"caller"`
		Owner       *string `json:"owner"`
		Tenant      *string `json:"tenant"`
		Key         string  `json:"key"`
		Document    string  `json:"document"`
		Refused     *bool   `json:"refused"`
	} `json:"scopes"`
	SSE []struct {
		Chunks []string     `json:"chunks"`
		Events [][][]string `json:"events"`
	} `json:"sse"`
	Usage struct {
		Chat []struct {
			Response       string  `json:"response"`
			CacheRequested bool    `json:"cache_requested"`
			HasUsage       bool    `json:"has_usage"`
			Complete       bool    `json:"complete"`
			ResponseID     *string `json:"response_id"`
			ModelVersion   *string `json:"model_version"`
			TrafficType    *string `json:"traffic_type"`
			Usage          *struct {
				PromptTokens        int64   `json:"prompt_tokens"`
				CachedInputTokens   int64   `json:"cached_input_tokens"`
				UncachedInputTokens int64   `json:"uncached_input_tokens"`
				OutputTokens        int64   `json:"output_tokens"`
				ReasoningTokens     int64   `json:"reasoning_tokens"`
				CacheWriteTokens    int64   `json:"cache_write_tokens"`
				CacheWriteTTL       *string `json:"cache_write_ttl"`
				TotalTokens         int64   `json:"total_tokens"`
				CacheStatus         string  `json:"cache_status"`
			} `json:"usage"`
		} `json:"chat"`
		Embedding []struct {
			Usage    string `json:"usage"`
			Complete bool   `json:"complete"`
		} `json:"embedding"`
		Cache []struct {
			Request   string `json:"request"`
			Requested bool   `json:"requested"`
			Mode      string `json:"mode"`
		} `json:"cache"`
	} `json:"usage"`
}

func loadVectors(t *testing.T) pythonVectors {
	t.Helper()
	raw, err := os.ReadFile("testdata/python_vectors.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var vectors pythonVectors
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatalf("decode vectors: %v", err)
	}
	if len(vectors.Canonical) == 0 || len(vectors.Errors) == 0 || len(vectors.Auth) == 0 {
		t.Fatal("vectors are empty: regenerate them from Python")
	}
	return vectors
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

func mustParse(t *testing.T, raw string) Value {
	t.Helper()
	v, err := ParseJSON([]byte(raw))
	if err != nil {
		t.Fatalf("parse %q: %v", raw, err)
	}
	return v
}

func TestCanonicalRequestBytesEqualPythonForEveryVector(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Canonical {
		body, err := ParseJSON([]byte(vector.Body))
		var got []byte
		if err == nil && body.Kind == KindObject {
			got, err = CanonicalRequest(body, vector.Source, vector.Forwarded)
		}
		keyable := err == nil && body.Kind == KindObject
		if keyable == vector.NotKeyable {
			t.Errorf("vector %d %q: keyable=%v, Python not_keyable=%v", i, vector.Body, keyable, vector.NotKeyable)
			continue
		}
		if keyable && string(got) != deref(vector.Canonical) {
			t.Errorf("vector %d:\n go     %s\n python %s", i, got, deref(vector.Canonical))
		}
	}
}

func TestResponseBodyBytesEqualStarletteForEveryVector(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Canonical {
		body, err := ParseJSON([]byte(vector.Body))
		var got []byte
		if err == nil {
			got, err = Encode(body, Format{})
		}
		if (err != nil) != (vector.ResponseBody == nil) {
			t.Errorf("vector %d %q: err=%v, Python rendered=%v", i, vector.Body, err, vector.ResponseBody != nil)
			continue
		}
		if err == nil && string(got) != *vector.ResponseBody {
			t.Errorf("vector %d:\n go     %s\n python %s", i, got, *vector.ResponseBody)
		}
	}
}

func TestScopeDocumentEqualsPythonAndUnusableOwnersAreRefused(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Scopes {
		if vector.Refused != nil {
			if OwnerID(deref(vector.Owner), false) == *vector.Refused {
				t.Errorf("vector %d owner %q: refused=%v in Python", i, deref(vector.Owner), *vector.Refused)
			}
			continue
		}
		got := ScopeDocument(ScopeInput{
			Environment: vector.Environment, Caller: vector.Caller, Owner: deref(vector.Owner),
			Tenant: deref(vector.Tenant), HasTenant: vector.Tenant != nil, Key: vector.Key,
		})
		if string(got) != vector.Document {
			t.Errorf("vector %d:\n go     %s\n python %s", i, got, vector.Document)
		}
	}
}

func TestProviderStatusMapsToTheSameClassAndErrorBodyAsPython(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Errors {
		fault := ClassifyStatus(vector.Status, []byte(vector.Body), vector.BYOK, deref(vector.RetryAfter))
		rejection := fault.Rejection
		if rejection == "" {
			rejection = "none"
		}
		if string(fault.Class) != vector.Class || rejection != vector.Rejection {
			t.Errorf("vector %d status %d body %q: got %s/%s, Python %s/%s", i, vector.Status, vector.Body,
				fault.Class, rejection, vector.Class, vector.Rejection)
			continue
		}
		if fault.HasRetryAfter != (vector.RetryAfterSeconds != nil) ||
			(fault.HasRetryAfter && fault.RetryAfterSeconds != *vector.RetryAfterSeconds) {
			t.Errorf("vector %d retry-after %q: got %v/%v", i, deref(vector.RetryAfter), fault.RetryAfterSeconds, fault.HasRetryAfter)
		}
		failure := FromProviderFault(fault, vector.BYOK)
		body, err := Encode(ErrorBody(failure), Format{})
		if err != nil || Status(failure) != vector.HTTPStatus || string(body) != vector.ResponseBody {
			t.Errorf("vector %d: got %d %s, Python %d %s", i, Status(failure), body, vector.HTTPStatus, vector.ResponseBody)
		}
	}
}

func TestRequestIDIsAcceptedOnlyAsACanonicalUUIDInEitherCase(t *testing.T) {
	t.Parallel()
	for _, vector := range loadVectors(t).RequestIDs {
		id, ok := RequestID(vector.Header, true)
		if ok != vector.Accepted {
			t.Errorf("header %q: accepted=%v, Python %v", vector.Header, ok, vector.Accepted)
		}
		if ok && !CanonicalUUID(id) {
			t.Errorf("header %q: returned non-canonical %q", vector.Header, id)
		}
	}
	if _, ok := RequestID("", false); ok {
		t.Error("an absent header was accepted")
	}
}

func TestBackoffEqualsPythonForEveryVector(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Backoff {
		fault := ProviderFault{Class: Provider429OmiPaid}
		if vector.RetryAfter != nil {
			fault.RetryAfterSeconds, fault.HasRetryAfter = *vector.RetryAfter, true
		}
		remaining := time.Duration(vector.Remaining * float64(time.Second))
		got := Backoff(vector.Attempt, fault, remaining, vector.Jitter)
		if diff := got.Microseconds() - vector.DelayMicros; diff < -1 || diff > 1 {
			t.Errorf("vector %d %+v: got %v", i, vector, got)
		}
	}
}

func TestSSEDecoderYieldsTheSameEventsPerChunkAsPython(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).SSE {
		var decoder SSEDecoder
		for j, chunk := range vector.Chunks {
			events, err := decoder.Feed([]byte(chunk))
			if err != nil {
				t.Fatalf("vector %d chunk %d: %v", i, j, err)
			}
			if len(events) != len(vector.Events[j]) {
				t.Errorf("vector %d chunk %d: %d events, Python %d", i, j, len(events), len(vector.Events[j]))
				continue
			}
			for k, event := range events {
				if event.Name != vector.Events[j][k][0] || event.Data != vector.Events[j][k][1] {
					t.Errorf("vector %d chunk %d event %d: got %+v, Python %v", i, j, k, event, vector.Events[j][k])
				}
			}
		}
	}
}

func TestChatUsageNormalisesTheSameCountsAsPython(t *testing.T) {
	t.Parallel()
	for i, vector := range loadVectors(t).Usage.Chat {
		receipt := ChatReceipt(mustParse(t, vector.Response), vector.CacheRequested)
		if receipt.HasUsage != vector.HasUsage || receipt.Complete != vector.Complete ||
			receipt.ResponseID != deref(vector.ResponseID) || receipt.ModelVersion != deref(vector.ModelVersion) ||
			receipt.TrafficType != deref(vector.TrafficType) {
			t.Errorf("vector %d %s: receipt %+v", i, vector.Response, receipt)
			continue
		}
		if vector.Usage == nil {
			continue
		}
		want := Usage{
			PromptTokens: vector.Usage.PromptTokens, CachedInputTokens: vector.Usage.CachedInputTokens,
			UncachedInputTokens: vector.Usage.UncachedInputTokens, OutputTokens: vector.Usage.OutputTokens,
			ReasoningTokens: vector.Usage.ReasoningTokens, OutputIncludesReasoning: true,
			CacheWriteTokens: vector.Usage.CacheWriteTokens, CacheWriteTTL: deref(vector.Usage.CacheWriteTTL),
			TotalTokens: vector.Usage.TotalTokens, CacheStatus: CacheStatus(vector.Usage.CacheStatus),
		}
		if receipt.Usage != want {
			t.Errorf("vector %d %s cache_requested=%v:\n go     %+v\n python %+v", i, vector.Response,
				vector.CacheRequested, receipt.Usage, want)
		}
	}
}

func TestEmbeddingUsageIsCompleteOnlyWhenPromptAndTotalAgree(t *testing.T) {
	t.Parallel()
	vectors := loadVectors(t).Usage
	for i, vector := range vectors.Embedding {
		response := mustParse(t, `{"usage":`+vector.Usage+`}`)
		if got := EmbeddingReceipt(response).Complete; got != vector.Complete {
			t.Errorf("vector %d %s: complete=%v, Python %v", i, vector.Usage, got, vector.Complete)
		}
	}
	for i, vector := range vectors.Cache {
		request := mustParse(t, vector.Request)
		if got := CacheRequested(request); got != vector.Requested {
			t.Errorf("cache vector %d %s: requested=%v, Python %v", i, vector.Request, got, vector.Requested)
		}
		if got := ChatCacheMode(request); got != vector.Mode {
			t.Errorf("cache vector %d %s: mode=%s, Python %s", i, vector.Request, got, vector.Mode)
		}
	}
}

func TestServiceAuthAdmitsAndRefusesTheSameRequestsAsPython(t *testing.T) {
	t.Parallel()
	const token = "test-gateway-service-token"
	lanes := []string{
		"task_extraction", "focus", "dictation", "suggestions", "live_notes", "screen_synthesis", "memory",
		"insight", "goals", "task_dedup", "task_prioritization", "home_suggestions", "embedding",
	}
	header := func(headers map[string]string, name string) Header {
		value, present := headers[name]
		return Header{Value: value, Present: present}
	}
	denials := map[Denial]string{
		DenyInvalidToken: "invalid service authentication", DenyMissingCaller: "missing service caller",
		DenyInvalidCaller: "invalid service caller", DenyCallerNotAllowed: "service caller is not allowed",
		DenyNotConfigured: "llm gateway service auth is not configured", Admitted: "",
	}
	for i, vector := range loadVectors(t).Auth {
		authorization := header(vector.Headers, "Authorization")
		supplied, ok := Bearer(authorization.Value, authorization.Present)
		caller, denial := Admit(Admission{
			TokenConfigured: true, TokenMatches: ok && supplied == token, Allowed: AllowedCallers(""),
			Caller: header(vector.Headers, "X-Omi-Service-Caller"), UserUID: header(vector.Headers, "X-Omi-User-Uid"),
			TenantID:     header(vector.Headers, "X-Omi-Tenant-Id"),
			UsageFeature: header(vector.Headers, "X-Omi-LLM-Feature"), AppPlatform: header(vector.Headers, "X-Omi-App-Platform"),
			ProductLane: header(vector.Headers, "X-Omi-Lane"), ClientPlatform: header(vector.Headers, "X-Omi-Client-Platform"),
			Lanes: lanes, Platforms: []string{"macos", "windows", "other", "unknown"},
		})
		if denials[denial] != vector.Result.Detail {
			t.Errorf("vector %d %v: denial %q, Python %d %q", i, vector.Headers, denials[denial], vector.Result.Status, vector.Result.Detail)
			continue
		}
		if denial != Admitted {
			continue
		}
		got := []string{caller.Name, caller.UserUID, caller.TenantID, caller.UsageFeature, caller.AppPlatform, caller.ProductLane, caller.ClientPlatform}
		want := []string{
			vector.Result.Name, deref(vector.Result.UserUID), deref(vector.Result.TenantID), deref(vector.Result.UsageFeature),
			deref(vector.Result.AppPlatform), deref(vector.Result.ProductLane), deref(vector.Result.ClientPlatform),
		}
		for field := range got {
			if got[field] != want[field] {
				t.Errorf("vector %d field %d: got %q, Python %q", i, field, got[field], want[field])
			}
		}
		if caller.HasProductLane != (vector.Result.ProductLane != nil) || caller.HasClient != (vector.Result.ClientPlatform != nil) {
			t.Errorf("vector %d: desktop tag presence differs from Python", i)
		}
	}
}

func TestPythonFloatIsShortestRoundTripWithPythonsNotationSwitch(t *testing.T) {
	t.Parallel()
	cases := map[float64]string{
		0: "0.0", 1: "1.0", -1.5: "-1.5", 1e15: "1000000000000000.0", 1e16: "1e+16", 1e-4: "0.0001",
		1e-5: "1e-05", 0.1: "0.1", 123456.789: "123456.789", 1.7976931348623157e308: "1.7976931348623157e+308",
		5e-324: "5e-324", 1.5e-7: "1.5e-07", 12345678901234567890: "1.2345678901234567e+19",
	}
	for input, want := range cases {
		if got := PythonFloat(input); got != want {
			t.Errorf("PythonFloat(%s) = %s, want %s", strconv.FormatFloat(input, 'g', -1, 64), got, want)
		}
	}
}
