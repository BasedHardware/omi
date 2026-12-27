package workstreamstore

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"io"
	"math"
	"math/big"
	"net/http"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/tiktoken-go/tokenizer/codec"
)

const embeddingLimit = 8191

// The gateway searches Unicode prefixes, retokenizing at each boundary.
func gatewayInput(text string) (string, error) {
	text = strings.ReplaceAll(text, "\x00", "")
	if text == "" {
		return " ", nil
	}
	if len(text) <= embeddingLimit {
		return text, nil
	}
	enc := codec.NewCl100kBase()
	_, tokens, err := enc.Encode(text)
	if err != nil || len(tokens) <= embeddingLimit {
		return text, err
	}
	// Cutting between symbols in the same regex run leaves its split
	// unchanged. At a final BPE token boundary, no merge crossed the
	// cut, so its token count is already known. Retokenize other cuts.
	boundaries := make([]int, len(text)+1)
	offset := 0
	for i, token := range tokens {
		offset += len(token)
		boundaries[offset] = i + 1
	}
	runes := []rune(text)
	lo, hi := 1, len(runes)
	for lo < hi {
		mid := (lo + hi + 1) / 2
		prefix := string(runes[:mid])
		count := boundaries[len(prefix)]
		if count == 0 || !unicode.IsSymbol(runes[mid-1]) || mid < len(runes) && !unicode.IsSymbol(runes[mid]) {
			count, err = enc.Count(prefix)
			if err != nil {
				return "", err
			}
		}
		if count <= embeddingLimit {
			lo = mid
		} else {
			hi = mid - 1
		}
	}
	return string(runes[:lo]), nil
}

func (s Intents) embed(ctx context.Context, text string) []float64 {
	if s.Index.Gateway != nil {
		gatewayCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
		defer cancel()
		input, err := gatewayInput(text)
		if err != nil {
			return nil
		}
		body := map[string]any{"model": "omi:auto:openai-embeddings", "input": []string{input}}
		values, absent := s.embeddingRequest(gatewayCtx, body, nil)
		if !absent {
			return values
		}
	}
	if s.Index.Direct == nil {
		return nil
	}
	ids, _, err := codec.NewCl100kBase().Encode(text)
	if err != nil {
		return nil
	}
	var chunks [][]uint
	for len(ids) > 0 {
		n := min(embeddingLimit, len(ids))
		chunks = append(chunks, ids[:n])
		ids = ids[n:]
	}
	body := map[string]any{"model": "text-embedding-3-large", "input": chunks, "encoding_format": "base64"}
	values, _ := s.embeddingRequest(ctx, body, chunks)
	return values
}

func (s Intents) embeddingRequest(ctx context.Context, payload map[string]any, chunks [][]uint) ([]float64, bool) {
	client, url := s.Index.Gateway, s.Index.GatewayURL
	direct := chunks != nil
	if direct {
		client, url = s.Index.Direct, s.Index.DirectURL
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, false
	}
	for attempt := 0; ; attempt++ {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, url+"/v1/embeddings", bytes.NewReader(body))
		if err != nil {
			return nil, false
		}
		req.Header.Set("Content-Type", "application/json")
		if !direct {
			req.Header.Set("X-Omi-Service-Caller", "backend")
			req.Header.Set("X-Omi-LLM-Feature", "openai_embeddings")
		}
		resp, sendErr := client.Do(req)
		values, absent, retry := embeddingResult(resp, sendErr, chunks)
		if !retry || attempt >= 2 {
			return values, absent
		}
		delay := embeddingBackoff(direct, resp, s.clock.Now(), attempt)
		select {
		case <-ctx.Done():
			return nil, false
		case <-s.clock.After(delay):
		}
	}
}

// LangChain weights the direct client's chunk vectors by token count. A
// single chunk is returned as supplied, without normalization.
func embeddingValues(raw []byte, chunks [][]uint) []float64 {
	var result struct {
		Data []struct {
			Embedding json.RawMessage `json:"embedding"`
		} `json:"data"`
	}
	if json.Unmarshal(raw, &result) != nil || len(result.Data) != max(1, len(chunks)) {
		return nil
	}
	var sum []float64
	total := 0
	for i, row := range result.Data {
		values := decodeEmbedding(row.Embedding, len(chunks) > 0)
		if len(values) == 0 {
			return nil
		}
		if len(chunks) <= 1 {
			return values
		}
		if i == 0 {
			sum = make([]float64, len(values))
		}
		if len(values) != len(sum) {
			return nil
		}
		for j, v := range values {
			sum[j] += v * float64(len(chunks[i]))
		}
		total += len(chunks[i])
	}
	var norm float64
	for j := range sum {
		sum[j] /= float64(total)
		norm += sum[j] * sum[j]
	}
	if norm == 0 {
		return nil
	}
	for j := range sum {
		sum[j] /= math.Sqrt(norm)
	}
	return sum
}

func embeddingResult(resp *http.Response, err error, chunks [][]uint) (values []float64, absent, retry bool) {
	direct := chunks != nil
	if err != nil {
		return nil, false, direct
	}
	status := resp.StatusCode
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	closeErr := resp.Body.Close()
	if readErr != nil || closeErr != nil {
		return nil, false, false
	}
	if status/100 == 2 {
		return embeddingValues(raw, chunks), false, false
	}
	if !direct && status == http.StatusNotFound {
		var result struct {
			Error map[string]any `json:"error"`
		}
		return nil, json.Unmarshal(raw, &result) != nil || result.Error == nil, false
	}
	retry = status == 502 || status == 503 || status == 504
	if direct {
		hint := resp.Header.Get("x-should-retry")
		retry = hint == "true" || hint != "false" && (status >= 500 || status == 408 || status == 409 || status == 429)
	}
	return nil, false, retry
}

func decodeEmbedding(raw json.RawMessage, direct bool) []float64 {
	var values []float64
	if direct && len(raw) > 0 && raw[0] == '"' {
		var encoded string
		if json.Unmarshal(raw, &encoded) != nil {
			return nil
		}
		b, err := base64.StdEncoding.DecodeString(encoded)
		if err != nil || len(b)%4 != 0 {
			return nil
		}
		for len(b) > 0 {
			values = append(values, float64(math.Float32frombits(binary.LittleEndian.Uint32(b))))
			b = b[4:]
		}
	} else if json.Unmarshal(raw, &values) != nil {
		return nil
	}
	return values
}

// The direct SDK accepts explicit delays up to a minute. Its normal
// jitter is 75–100% of the backoff, whereas the gateway uses 50–100%.
func embeddingBackoff(direct bool, resp *http.Response, now time.Time, attempt int) time.Duration {
	base, spread := 50*time.Millisecond, 50*time.Millisecond
	if direct {
		if resp != nil {
			seconds := retryAfter(resp.Header, now)
			if seconds > 0 && seconds <= 60 {
				return time.Duration(seconds * float64(time.Second))
			}
		}
		base, spread = 375*time.Millisecond, 125*time.Millisecond
	}
	jitter, err := rand.Int(rand.Reader, big.NewInt(int64(spread)))
	if err != nil {
		return base << attempt
	}
	return (base + time.Duration(jitter.Int64())) << attempt
}

func retryAfter(header http.Header, now time.Time) float64 {
	if ms, err := strconv.ParseFloat(header.Get("Retry-After-Ms"), 64); err == nil {
		return ms / 1000
	}
	value := header.Get("Retry-After")
	if seconds, err := strconv.ParseFloat(value, 64); err == nil {
		return seconds
	}
	if deadline, err := http.ParseTime(value); err == nil {
		return deadline.Sub(now).Seconds()
	}
	return 0
}

// Keep Python float spelling for the provider, including zero coordinates.
func embeddingNumbers(values []float64) []json.Number {
	out := make([]json.Number, len(values))
	for i, v := range values {
		if a := math.Abs(v); a != 0 && (a < 1e-4 || a >= 1e16) {
			out[i] = json.Number(strconv.FormatFloat(v, 'e', -1, 64))
			continue
		}
		text := strconv.FormatFloat(v, 'f', -1, 64)
		if !strings.Contains(text, ".") {
			text += ".0"
		}
		out[i] = json.Number(text)
	}
	return out
}
