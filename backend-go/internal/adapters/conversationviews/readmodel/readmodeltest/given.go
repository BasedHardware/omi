package readmodeltest

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"io"
	"io/fs"
	"os"
	"testing"
	"time"
)

// CorpusDir is the recorded HTTP cases, relative to a component package (readmodel/<pkg>).
const CorpusDir = "../../../../../parity/corpus/conversations-read"

// Given is one recorded HTTP case's seeded state: the clock, environment and Redis strings
// Python ran with, and its Firestore documents by path (given.firestore, or the unpacked
// given.firestore_packed), each decoded as DecodeValue decodes a mapValue.
type Given struct {
	Clock     time.Time
	Env       map[string]string
	Redis     map[string]string
	Documents map[string]map[string]any
}

// LoadGiven reads the given of the corpus case whose id is caseID (a tap's Case).
func LoadGiven(tb testing.TB, caseID string) Given {
	tb.Helper()
	raw, err := fs.ReadFile(os.DirFS(CorpusDir), caseID+".json")
	if err != nil {
		tb.Fatalf("corpus: %v", err)
	}
	var c struct {
		Given struct {
			Clock     time.Time                  `json:"clock"`
			Env       map[string]string          `json:"env"`
			Redis     map[string]string          `json:"redis"`
			Firestore map[string]json.RawMessage `json:"firestore"`
			Packed    *struct {
				Encoding string `json:"encoding"`
				Data     string `json:"data"`
			} `json:"firestore_packed"`
		} `json:"given"`
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		tb.Fatalf("corpus %s: %v", caseID, err)
	}
	docs := c.Given.Firestore
	if p := c.Given.Packed; p != nil {
		if p.Encoding != "gzip+base64" || len(docs) > 0 {
			tb.Fatalf("corpus %s: firestore_packed is gzip+base64 only, and not beside firestore", caseID)
		}
		docs = unpackDocuments(tb, caseID, p.Data)
	}
	g := Given{Clock: c.Given.Clock.UTC(), Env: c.Given.Env, Redis: c.Given.Redis, Documents: map[string]map[string]any{}}
	for path, doc := range docs {
		fields, err := DecodeValue(json.RawMessage(`{"mapValue":` + string(doc) + `}`))
		if err != nil {
			tb.Fatalf("corpus %s: %s: %v", caseID, path, err)
		}
		m, ok := fields.(map[string]any)
		if !ok {
			tb.Fatalf("corpus %s: %s: not a document", caseID, path)
		}
		g.Documents[path] = m
	}
	return g
}

func unpackDocuments(tb testing.TB, caseID, data string) map[string]json.RawMessage {
	tb.Helper()
	zipped, err := base64.StdEncoding.DecodeString(data)
	if err != nil {
		tb.Fatalf("corpus %s: firestore_packed: %v", caseID, err)
	}
	zr, err := gzip.NewReader(bytes.NewReader(zipped))
	if err != nil {
		tb.Fatalf("corpus %s: firestore_packed: %v", caseID, err)
	}
	plain, err := io.ReadAll(zr)
	if err != nil {
		tb.Fatalf("corpus %s: firestore_packed: %v", caseID, err)
	}
	var docs map[string]json.RawMessage
	if err := json.Unmarshal(plain, &docs); err != nil {
		tb.Fatalf("corpus %s: firestore_packed: %v", caseID, err)
	}
	return docs
}
