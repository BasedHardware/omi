package goalstore

import (
	"bytes"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Python's receipt hash uses sorted, compact JSON with ASCII escapes and default=str.
func requestHash(data goals.Document) string {
	var b bytes.Buffer
	appendPythonJSON(&b, data)
	return digest(b.String())
}

func appendPythonJSON(b *bytes.Buffer, value any) {
	switch v := value.(type) {
	case goals.Document:
		b.WriteByte('{')
		for i, key := range slices.Sorted(maps.Keys(v)) {
			if i != 0 {
				b.WriteByte(',')
			}
			pyvalue.WriteString(b, key)
			b.WriteByte(':')
			appendPythonJSON(b, v[key])
		}
		b.WriteByte('}')
	case []any:
		b.WriteByte('[')
		for i, item := range v {
			if i != 0 {
				b.WriteByte(',')
			}
			appendPythonJSON(b, item)
		}
		b.WriteByte(']')
	case string:
		pyvalue.WriteString(b, v)
	case time.Time:
		format := "2006-01-02 15:04:05"
		if v.Nanosecond() != 0 {
			format += ".000000"
		}
		pyvalue.WriteString(b, v.Format(format+"-07:00"))
	case float64:
		b.WriteString(pyvalue.Float(v))
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case nil:
		b.WriteString("null")
	default:
		fmt.Fprint(b, v)
	}
}
