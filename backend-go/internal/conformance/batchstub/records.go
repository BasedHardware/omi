package batchstub

import (
	"bytes"
	"fmt"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

type decision struct {
	owner, kind, id, boundary, disposition string
	shared, issued                         map[string]any
	calls                                  []batchcompare.External
}

type stream struct {
	envelope batchcompare.Envelope
	records  []batchcompare.Record
	seq      map[[3]string]uint64
}

func (s *stream) emit(d decision, now time.Time) {
	key := [3]string{d.owner, d.kind, d.id}
	s.seq[key]++
	envelope := s.envelope
	envelope.EmittedAt = now.Format(time.RFC3339Nano)
	if d.shared == nil {
		d.shared = map[string]any{}
	}
	if d.issued == nil {
		d.issued = map[string]any{}
	}
	if d.calls == nil {
		d.calls = []batchcompare.External{}
	}
	s.records = append(s.records, batchcompare.Record{
		Schema: batchcompare.Schema, Envelope: envelope,
		Key: batchcompare.Key{
			Owner: d.owner, Subject: batchcompare.Subject{Kind: d.kind, ID: d.id},
			Boundary: d.boundary, Seq: s.seq[key],
		},
		Disposition: d.disposition, Shared: d.shared, Issued: d.issued, External: d.calls,
		Duration: map[string]string{}, Instant: map[string]string{}, Digest: map[string]string{},
		Evidence: map[string]any{"clock_mode": "relational"},
	})
}

func (s *stream) jsonl() ([]byte, error) {
	var output bytes.Buffer
	for _, row := range s.records {
		data, err := batchcompare.CanonicalJSON(row)
		if err != nil {
			return nil, err
		}
		if _, err := batchcompare.Decode(data); err != nil {
			return nil, fmt.Errorf("encode %s decision: %w", row.Key.Boundary, err)
		}
		output.Write(data)
		output.WriteByte('\n')
	}
	return output.Bytes(), nil
}

func (p piece) decision(boundary, disposition string) decision {
	return decision{owner: p.owner, kind: "unit", id: p.id, boundary: boundary, disposition: disposition}
}

func seconds(n float64) string {
	return strconv.FormatFloat(n, 'f', 3, 64)
}

func unitID(content string, index int) string {
	return digest([]byte(content + ":" + strconv.Itoa(index)))
}
