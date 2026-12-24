package transcriptparts

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	// vectorSecret is backend/tests/conftest.py's synthetic ENCRYPTION_SECRET.
	vectorSecret = "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv"
	vectorOwner  = "synthetic-uid-1"
	vectorCID    = "go-written"
)

// segments builds n stored segments in time order with text that does not compress away.
func segments(n int) []any {
	out := make([]any, n)
	for i := range out {
		text := fmt.Sprintf("line %d %x %x", i, i*2654435761, i*40503)
		out[i] = map[string]any{"id": fmt.Sprintf("s%05d", i), "text": text, "speaker": "SPEAKER_00", "speaker_id": json.Number("0"),
			"is_user": false, "start": json.Number(fmt.Sprintf("%d.25", i)), "end": json.Number(fmt.Sprintf("%d.75", i))}
	}
	return out
}

func written(t *testing.T, w *Write, previous map[string][]byte) map[string][]byte {
	t.Helper()
	blobs := map[string][]byte{}
	for _, key := range w.Live {
		blob, ok := w.Blobs[key]
		if !ok {
			blob, ok = previous[key]
		}
		if !ok {
			t.Fatalf("part %s is neither written nor stored", key)
		}
		blobs[key] = blob
	}
	return blobs
}

// stored is the manifest as Firestore returns it.
func stored(t *testing.T, w *Write) map[string]any {
	t.Helper()
	m := map[string]any{}
	for key, value := range w.Manifest {
		switch v := value.(type) {
		case []string:
			list := make([]any, len(v))
			for i, s := range v {
				list[i] = s
			}
			m[key] = list
		case []int64:
			list := make([]any, len(v))
			for i, s := range v {
				list[i] = s
			}
			m[key] = list
		case []float64:
			list := make([]any, len(v))
			for i, s := range v {
				list[i] = s
			}
			m[key] = list
		default:
			m[key] = value
		}
	}
	return m
}

func same(t *testing.T, got, want []any) {
	t.Helper()
	a, errA := json.Marshal(got)
	b, errB := json.Marshal(want)
	if errA != nil || errB != nil {
		t.Fatal(errA, errB)
	}
	if !bytes.Equal(a, b) {
		t.Fatalf("decoded %d segments differ from the %d written", len(got), len(want))
	}
}

func TestPrepareRoundTripsAndReusesUnchangedParts(t *testing.T) {
	codec := crypt.New(vectorSecret)
	first := segments(500)
	w, err := Prepare(codec, vectorOwner, vectorCID, first, nil, printTime)
	if err != nil || w == nil || len(w.Live) < 2 {
		t.Fatalf("prepare: %v %v", w, err)
	}
	for _, blob := range w.Blobs {
		if len(blob) > maxPartBytes {
			t.Fatalf("part of %d bytes", len(blob))
		}
	}
	m, err := Parse(vectorCID, stored(t, w))
	if err != nil {
		t.Fatal(err)
	}
	blobs := written(t, w, nil)
	got, err := m.Decode(codec, vectorOwner, blobs)
	if err != nil {
		t.Fatal(err)
	}
	same(t, got, first)

	// Speech after the end keeps every part and grows the tail.
	grown := segments(560)
	next, err := Prepare(codec, vectorOwner, vectorCID, grown, &m, printTime)
	if err != nil || next == nil {
		t.Fatal(err)
	}
	if !slices.Equal(next.Live[:len(w.Live)], w.Live) || len(Retiring(w.Live, next.Live)) != 0 {
		t.Fatalf("growth rewrote parts: %v then %v", w.Live, next.Live)
	}
	m2, err := Parse(vectorCID, stored(t, next))
	if err != nil {
		t.Fatal(err)
	}
	got, err = m2.Decode(codec, vectorOwner, written(t, next, blobs))
	if err != nil {
		t.Fatal(err)
	}
	same(t, got, grown)

	// A late line inside the first part replaces that part only. Its group now holds 97
	// lines, so it is written as two parts, as Python cuts it.
	late := slices.Clone(grown)
	line := map[string]any{"id": "late", "text": "late words", "start": json.Number("3.5"), "end": json.Number("3.9"), "speaker": "SPEAKER_01"}
	late = slices.Insert(late, 4, any(line))
	third, err := Prepare(codec, vectorOwner, vectorCID, late, &m2, printTime)
	if err != nil || third == nil {
		t.Fatal(err)
	}
	retiring := Retiring(next.Live, third.Live)
	if len(retiring) != 1 || retiring[0] != next.Live[0] || len(third.Blobs) != 2 || !slices.Equal(third.Live[2:], next.Live[1:]) {
		t.Fatalf("late line retired %v and wrote %d parts", retiring, len(third.Blobs))
	}
	m3, err := Parse(vectorCID, stored(t, third))
	if err != nil {
		t.Fatal(err)
	}
	got, err = m3.Decode(codec, vectorOwner, written(t, third, written(t, next, blobs)))
	if err != nil {
		t.Fatal(err)
	}
	same(t, got, late)
}

func TestPrepareRefusesWhatItCannotStoreInOrder(t *testing.T) {
	codec := crypt.New(vectorSecret)
	out := segments(300)
	out[0], out[1] = out[1], out[0]
	if _, err := Prepare(codec, vectorOwner, vectorCID, out, nil, printTime); err == nil {
		t.Fatal("out-of-order lines were grouped by time")
	}
	if _, err := Prepare(codec, vectorOwner, vectorCID, segments(10), nil, printTime); err == nil {
		t.Fatal("a new transcript that fits one part needs no parts")
	}
}

func TestPlanMarkerQueuesRetiredParts(t *testing.T) {
	a, b, c := ID([]byte("a")), ID([]byte("b")), ID([]byte("c"))
	now := "server-time"
	marker, err := PlanMarker(nil, []string{a}, now)
	if queued, isMap := marker["parts"].(map[string]any); err != nil || !isMap || queued[a] != now || marker[dueField] != now {
		t.Fatalf("new marker: %v %v", marker, err)
	}
	older := time.Unix(100, 0).UTC()
	marker, err = PlanMarker(map[string]any{"parts": map[string]any{a: older, b: older.Add(time.Minute)}, dueField: older}, []string{b, c}, now)
	parts, isMap := marker["parts"].(map[string]any)
	if err != nil || !isMap || parts[a] != older || parts[b] != now || parts[c] != now || marker[dueField] != older {
		t.Fatalf("merged marker: %v %v", marker, err)
	}
	if _, err := PlanMarker(map[string]any{"parts": map[string]any{a: older}, dueField: older.Add(time.Second)}, []string{b}, now); err == nil {
		t.Fatal("a marker due at the wrong time was trusted")
	}
	full := map[string]any{}
	for i := range maxQueued {
		full[ID(fmt.Appendf(nil, "%d", i))] = older
	}
	if _, err := PlanMarker(map[string]any{"parts": full, dueField: older}, []string{a}, now); err == nil {
		t.Fatal("a full retirement queue took another part")
	}
}

// goVectors is testdata/go_written_vectors.json: parts written by Prepare, read back by
// Python's Manifest.decode in backend/tests/unit/test_go_written_multipart_transcript.py and
// by Go's API reader in storedcodec.
type goVectors struct {
	Secret   string          `json:"secret"`
	Owner    string          `json:"owner"`
	CID      string          `json:"conversation_id"`
	Manifest json.RawMessage `json:"manifest"`
	Parts    []string        `json:"parts_b64"`
	Expected []any           `json:"segments"`
	// Tracked is the parent's transcript_part_retirement_tracked for these parts.
	Tracked string `json:"tracked"`
}

func TestGoWrittenVectorsDecode(t *testing.T) {
	codec := crypt.New(vectorSecret)
	if os.Getenv("TRANSCRIPTPARTS_WRITE_VECTORS") == "1" {
		writeVectors(t, codec)
	}
	data, err := os.ReadFile("testdata/go_written_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v goVectors
	if err = json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	var wire map[string]any
	dec := json.NewDecoder(bytes.NewReader(v.Manifest))
	dec.UseNumber()
	if err = dec.Decode(&wire); err != nil {
		t.Fatal(err)
	}
	manifest := fromWire(t, wire)
	m, err := Parse(v.CID, manifest)
	if err != nil {
		t.Fatal(err)
	}
	blobs := map[string][]byte{}
	for _, encoded := range v.Parts {
		blob, decodeErr := base64.StdEncoding.DecodeString(encoded)
		if decodeErr != nil {
			t.Fatal(decodeErr)
		}
		blobs[ID(blob)] = blob
	}
	got, err := m.Decode(codec, v.Owner, blobs)
	if err != nil {
		t.Fatal(err)
	}
	same(t, got, v.Expected)
	if Tracked(m.Parts()) != v.Tracked {
		t.Fatal("the tracked fingerprint changed")
	}
}

func writeVectors(t *testing.T, codec crypt.Codec) {
	t.Helper()
	input := segments(260)
	// Text Go and Python encode differently, and a sealed sidecar, so Python's reader checks
	// that Go stored Python's fingerprint for each part.
	asSegment(input[5])["text"] = "café & <b>naïve</b> 東京 😀"
	record, err := json.Marshal(map[string]any{"id": "s00007", "values": map[string]any{
		"provider_speaker": map[string]any{"id": 2, "scope": "final:batch:vector", "provider": "deepgram", "timing_store": "batch"}}})
	if err != nil {
		t.Fatal(err)
	}
	sealed, err := codec.Seal(vectorOwner, record)
	if err != nil {
		t.Fatal(err)
	}
	asSegment(input[7])[groupingField] = sealed
	w, err := Prepare(codec, vectorOwner, vectorCID, input, nil, printTime)
	if err != nil {
		t.Fatal(err)
	}
	var parts []string
	for _, key := range w.Live {
		parts = append(parts, base64.StdEncoding.EncodeToString(w.Blobs[key]))
	}
	manifest, err := json.Marshal(toWire(w.Manifest))
	if err != nil {
		t.Fatal(err)
	}
	out, err := json.MarshalIndent(goVectors{Secret: vectorSecret, Owner: vectorOwner, CID: vectorCID,
		Manifest: manifest, Parts: parts, Expected: input, Tracked: Tracked(w.Live)}, "", " ")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile("testdata/go_written_vectors.json", append(out, '\n'), 0o644); err != nil {
		t.Fatal(err)
	}
}

// toWire writes bytes as {"bytes_b64": …}, the storedcodec vector convention.
func toWire(value any) any {
	switch v := value.(type) {
	case []byte:
		return map[string]any{"bytes_b64": base64.StdEncoding.EncodeToString(v)}
	case map[string]any:
		out := map[string]any{}
		for key, item := range v {
			out[key] = toWire(item)
		}
		return out
	}
	return value
}

// fromWire reads a vector as Firestore returns the document: bytes, int64, float64, []any.
func fromWire(t *testing.T, value any) any {
	t.Helper()
	switch v := value.(type) {
	case map[string]any:
		if encoded, ok := v["bytes_b64"].(string); ok && len(v) == 1 {
			blob, err := base64.StdEncoding.DecodeString(encoded)
			if err != nil {
				t.Fatal(err)
			}
			return blob
		}
		for key, item := range v {
			v[key] = fromWire(t, item)
		}
	case []any:
		for i, item := range v {
			v[i] = fromWire(t, item)
		}
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return n
		}
		f, err := v.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	}
	return value
}

// printTime dates shadow predictions in fingerprints.
var printTime = time.Date(2026, 12, 23, 0, 0, 0, 0, time.UTC)
