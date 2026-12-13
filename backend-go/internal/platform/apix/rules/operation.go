// Package rules holds the shell's decisions as pure functions: policy validation, the error
// mapping, the limiter arithmetic, the deletion-gate decision, the operation id's material
// and the request log fields. Nothing here does I/O or reads a clock.
package rules

import (
	"strconv"
	"strings"
)

// OperationIDLength is the number of hex characters of an operation id.
const OperationIDLength = 32

const operationVersion = "apix-operation/v1"

// OperationFacts is what an operation id depends on.
type OperationFacts struct {
	Tenant, Unit, Method, Pattern string
	// IdempotencyKey is the client's header value; empty means none was sent.
	IdempotencyKey string
	// RequestID is the shell's id for this request.
	RequestID string
	// Step names the paid or external call inside the request.
	Step string
}

// OperationMaterial returns the bytes an operation id is the hash of. Each field is
// length-prefixed, so no two different sets of facts produce the same material.
//
// With a client Idempotency-Key the material does not include the request id: a retry of
// the request yields the same operation. Without one, each request is its own operation.
func OperationMaterial(f OperationFacts) string {
	source, value := "request", f.RequestID
	if key := strings.TrimSpace(f.IdempotencyKey); key != "" {
		source, value = "idempotency-key", key
	}
	var b strings.Builder
	for _, field := range []string{operationVersion, f.Tenant, f.Unit, f.Method + " " + f.Pattern, source, value, f.Step} {
		b.WriteString(strconv.Itoa(len(field)))
		b.WriteByte(':')
		b.WriteString(field)
	}
	return b.String()
}
