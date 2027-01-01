package syncstore

import (
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// PlaybackJSON preserves Firestore integers and floats in the worker's sorted JSON fingerprints.
func PlaybackJSON(v any) ([]byte, error) {
	return playbackValue(v).Encode(pushd.JSONStyle{SortKeys: true})
}

func playbackValue(v any) pushd.JSONValue {
	switch x := v.(type) {
	case map[string]any:
		fields := make([]pushd.JSONMember, 0, len(x))
		for key, item := range x {
			fields = append(fields, pushd.JSONMember{Key: key, Value: playbackValue(item)})
		}
		return pushd.JObject(fields...)
	case []any:
		items := make([]pushd.JSONValue, len(x))
		for i, item := range x {
			items[i] = playbackValue(item)
		}
		return pushd.JList(items...)
	case string:
		return pushd.JStr(x)
	case bool:
		return pushd.JBool(x)
	case int64:
		return pushd.JInt(x)
	case float64:
		return pushd.JFloat(x)
	case time.Time:
		layout := "2006-01-02 15:04:05"
		if x.Nanosecond()/1000 != 0 {
			layout += ".000000"
		}
		return pushd.JStr(x.UTC().Format(layout + "-07:00"))
	case nil:
		return pushd.JNull()
	default:
		return pushd.JStr(fmt.Sprint(v))
	}
}
