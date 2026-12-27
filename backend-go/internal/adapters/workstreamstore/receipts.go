package workstreamstore

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strconv"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type mutationReceipt[T any] struct {
	Hash      string    `firestore:"request_hash"`
	Result    *T        `firestore:"result"`
	CreatedAt time.Time `firestore:"created_at"`
}

func beginMutation[T any](tx *docstore.Tx, owner string, in workstreams.Mutation, operation, hash string) (docstore.Ref, *T, error) {
	if err := checkGeneration(tx, owner, in.Generation); err != nil {
		return docstore.Ref{}, nil, err
	}
	id := stableDocumentID("mutation", owner, strconv.FormatInt(in.Generation, 10), operation, in.Key)
	ref, err := docstore.Doc("users", owner, "workflow_mutation_receipts", id)
	if err != nil {
		return docstore.Ref{}, nil, err
	}
	var receipt mutationReceipt[T]
	found, err := tx.Get(ref, &receipt)
	if err != nil {
		return docstore.Ref{}, nil, err
	}
	if found && (receipt.Hash != hash || receipt.Result == nil) {
		return docstore.Ref{}, nil, workstreams.ErrWorkflowConflict
	}
	return ref, receipt.Result, nil
}

func finishMutation[T any](tx *docstore.Tx, ref docstore.Ref, hash string, result T, now time.Time) error {
	return tx.Create(ref, mutationReceipt[T]{Hash: hash, Result: &result, CreatedAt: now})
}

// mutationHash matches Python's compact, sorted, ASCII JSON receipt hash. Marshaling a
// map sorts its keys. json.Number retains the decimal point of a Python float.
func mutationHash(fields map[string]any) (string, error) {
	var raw bytes.Buffer
	encoder := json.NewEncoder(&raw)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(fields); err != nil {
		return "", err
	}
	return asciiDigest(raw.Bytes())
}

func asciiDigest(encoded []byte) (string, error) {
	var ascii bytes.Buffer
	for _, r := range string(bytes.TrimSuffix(encoded, []byte("\n"))) {
		switch {
		case r >= 32 && r < 127:
			ascii.WriteRune(r)
		case r <= 0xffff:
			if _, err := fmt.Fprintf(&ascii, "\\u%04x", r); err != nil {
				return "", err
			}
		default:
			a, b := utf16.EncodeRune(r)
			if _, err := fmt.Fprintf(&ascii, "\\u%04x\\u%04x", a, b); err != nil {
				return "", err
			}
		}
	}
	sum := sha256.Sum256(ascii.Bytes())
	return hex.EncodeToString(sum[:]), nil
}
