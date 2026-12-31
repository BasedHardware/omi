// Package recording owns the dark recording projection. No serving decisions depend on it.
package recording

import "github.com/BasedHardware/omi/backend-go/internal/recording/rules"

// OwnerID shares the domain definition used by the pure rules.
type OwnerID = rules.OwnerID

// OriginID shares the domain definition used by the pure rules.
type OriginID = rules.OriginID

// SpanID shares the domain definition used by the pure rules.
type SpanID = rules.SpanID

// FactID shares the domain definition used by the pure rules.
type FactID = rules.FactID

// Row shares the domain definition used by the pure rules.
type Row = rules.Row

// Fact shares the domain definition used by the pure rules.
type Fact = rules.Fact
