package docstore

import "cloud.google.com/go/firestore"

// CounterDelta supplies a nested increment in the same fenced merge as
// desktop usage timestamps. IncrementCounters only handles top-level fields.
func CounterDelta[T int64 | float64](n T) any { return firestore.Increment(n) }
