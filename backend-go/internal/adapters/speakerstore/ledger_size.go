package speakerstore

import (
	"math/bits"
	"time"
)

// Python caps the serialized Firestore Document, not the JSON payload.
// Document.fields and MapValue.fields use the same map-entry encoding.
func jobMapSize(row fields) int {
	total := 0
	for key, value := range row {
		entry := lengthDelimited(len(key)) + lengthDelimited(jobValueSize(value))
		total += lengthDelimited(entry)
	}
	return total
}

func lengthDelimited(n int) int { return 1 + varintSize(int64(n)) + n }

func varintSize(n int64) int {
	if n < 0 {
		return 10
	}
	return max(1, (bits.Len64(uint64(n))+6)/7)
}

func jobValueSize(v any) int {
	switch x := v.(type) {
	case string:
		return 1 + lengthDelimited(len(x)) // two-byte field tags 17 and 18
	case []byte:
		return 1 + lengthDelimited(len(x))
	case int64:
		return 1 + varintSize(x)
	case float64:
		return 9
	case time.Time:
		size := 0
		if x.Unix() != 0 {
			size += 1 + varintSize(x.Unix())
		}
		if x.Nanosecond() != 0 {
			size += 1 + varintSize(int64(x.Nanosecond()))
		}
		return lengthDelimited(size)
	case fields:
		return lengthDelimited(jobMapSize(x))
	case []any:
		size := 0
		for _, item := range x {
			size += lengthDelimited(jobValueSize(item))
		}
		return lengthDelimited(size)
	default:
		return 2 // boolean or null
	}
}
