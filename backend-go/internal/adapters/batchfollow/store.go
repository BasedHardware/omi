// Package batchfollow publishes a quiet session's summary wake.
package batchfollow

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"time"
)

// ErrConfiguration indicates that the adapter lacks a usable dispatch configuration.
var ErrConfiguration = errors.New("session summary: missing configuration")

type document = map[string]any

func field[T any](row document, name string) T {
	if result, ok := row[name].(T); ok {
		return result
	}
	var zero T
	return zero
}

func digest(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

func epochSeconds(t time.Time) float64 {
	return float64(t.Unix()) + float64(t.Nanosecond())/float64(time.Second)
}
