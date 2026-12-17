package speakerstail

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"strings"
	"unicode/utf8"
)

// exact rejects duplicate keys, including escaped aliases, before a map can lose them.
func exact(raw []byte, keys ...string) bool {
	d := json.NewDecoder(bytes.NewReader(raw))
	tok, err := d.Token()
	if err != nil || tok != json.Delim('{') {
		return false
	}
	left := map[string]bool{}
	for _, k := range keys {
		left[k] = true
	}
	for d.More() {
		key, e := d.Token()
		k, ok := key.(string)
		var v json.RawMessage
		if e != nil || !ok || !left[k] || d.Decode(&v) != nil {
			return false
		}
		delete(left, k)
	}
	return len(left) == 0
}

func hexID(v string, n int) bool { return len(v) == n && strings.Trim(v, "0123456789abcdef") == "" }

func validSource(s Source) bool { return hexID(s.Device, 64) && hexID(s.Epoch, 32) }

func ordinal(n *int64) bool { return n != nil && *n >= 0 && *n < 1<<53 }

// ParseEnvelope validates exact journal fields, geometry and manifest before dispatch.
func ParseEnvelope(raw []byte, transport string) (Envelope, bool) {
	var row struct {
		Source
		Version    int               `json:"version"`
		Operation  string            `json:"operation"`
		Generation *int64            `json:"generation"`
		End        *int64            `json:"end"`
		Manifest   string            `json:"manifest"`
		Leaves     []json.RawMessage `json:"leaves"`
	}
	if len(raw) > MaxEnvelope || !utf8.Valid(raw) || !oneOf(transport, Upload, Socket) || json.Unmarshal(raw, &row) != nil || row.Version != 1 || !validSource(row.Source) || !ordinal(row.Generation) {
		return Envelope{}, false
	}
	r := Envelope{Source: row.Source, Transport: transport, Operation: row.Operation, Generation: *row.Generation, End: row.End, Manifest: row.Manifest}
	fields := []string{"version", "device", "epoch", "generation", "operation"}
	if r.Operation == "end" {
		return r, ordinal(row.End) && exact(raw, append(fields, "end")...)
	}
	if !oneOf(r.Operation, "put", "offer") || len(row.Leaves) < 1 || len(row.Leaves) > 60 || !exact(raw, append(fields, "manifest", "leaves")...) {
		return r, false
	}
	var end int64
	for i, data := range row.Leaves {
		l, ok := leaf(data, r.Operation == "put")
		if !ok || l.Start < end || i > 0 && l.Start/3000 != r.Leaves[0].Start/3000 {
			return r, false
		}
		end = l.Start + int64(l.Count)
		r.Leaves = append(r.Leaves, l)
	}
	proof, err := Manifest(r.Source, r.Leaves)
	return r, err == nil && proof == r.Manifest
}

// Manifest commits to the ordered sparse extents of a validated source.
func Manifest(s Source, leaves []Leaf) (string, error) {
	prefix, err := hex.DecodeString(s.Device + s.Epoch)
	if err != nil {
		return "", err
	}
	proof := append([]byte("omi.pendant.manifest\x00\x01omi.pendant.opus16k.mono.leaf\x00\x01"), prefix...)
	for _, l := range leaves {
		digest, e := hex.DecodeString(l.SHA256)
		if e != nil {
			return "", e
		}
		proof = binary.BigEndian.AppendUint64(proof, uint64(l.Start&((1<<53)-1)))
		proof = append(proof, byte(l.Count&63))
		proof = append(proof, digest...)
	}
	hash := sha256.Sum256(proof)
	return hex.EncodeToString(hash[:]), nil
}

func leaf(raw []byte, put bool) (Leaf, bool) {
	var v struct {
		Start  *int64  `json:"start"`
		Count  int     `json:"count"`
		SHA256 string  `json:"sha256"`
		Body   *string `json:"body"`
	}
	keys := []string{"start", "count", "sha256"}
	if put {
		keys = append(keys, "body")
	}
	if !exact(raw, keys...) || json.Unmarshal(raw, &v) != nil || !ordinal(v.Start) || v.Count < 1 || v.Count > 50 || !hexID(v.SHA256, 64) {
		return Leaf{}, false
	}
	l := Leaf{Start: *v.Start, Count: v.Count, SHA256: v.SHA256}
	end := l.Start + int64(l.Count)
	if !ordinal(&end) || l.Start/3000 != (end-1)/3000 {
		return Leaf{}, false
	}
	if put {
		if v.Body == nil || strings.ContainsAny(*v.Body, "\r\n") {
			return Leaf{}, false
		}
		data, err := base64.StdEncoding.DecodeString(*v.Body)
		h := sha256.Sum256(data)
		if err != nil || hex.EncodeToString(h[:]) != l.SHA256 {
			return Leaf{}, false
		}
		l.Body = data
	}
	return l, true
}
