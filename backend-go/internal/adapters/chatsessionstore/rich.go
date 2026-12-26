package chatsessionstore

import (
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The message's embedded rich fields, validated and serialized as backend/models/chat.py's
// Message does through FastAPI. Each projector returns false where Pydantic raises, which
// skips the whole message (Message.deserialize_many_safe).

// projectFiles is files: List[FileChat] = [].
func projectFiles(fields map[string]any) ([]any, bool) {
	raw, present := fields["files"]
	if !present {
		return []any{}, true
	}
	items, ok := raw.([]any)
	if !ok {
		return nil, false
	}
	out := make([]any, 0, len(items))
	for _, item := range items {
		file, fileOK := projectFile(item)
		if !fileOK {
			return nil, false
		}
		out = append(out, file)
	}
	return out, true
}

// projectFile is FileChat.
func projectFile(item any) (map[string]any, bool) {
	file, ok := item.(map[string]any)
	if !ok {
		return nil, false
	}
	row := map[string]any{}
	for _, key := range []string{"id", "name", "mime_type", "openai_file_id"} {
		text, textOK := file[key].(string)
		if !textOK {
			return nil, false
		}
		row[key] = text
	}
	for _, key := range []string{"thumbnail", "thumb_name"} {
		value, present := file[key]
		switch v := value.(type) {
		case nil:
			row[key] = nil
			if !present {
				row[key] = ""
			}
		case string:
			row[key] = v
		default:
			return nil, false
		}
	}
	created, ok := pyDatetime(file["created_at"])
	if !ok {
		return nil, false
	}
	row["created_at"] = created
	row["video"] = nil
	if v, present := file["video"]; present && v != nil {
		video, videoOK := projectVideo(v)
		if !videoOK {
			return nil, false
		}
		row["video"] = video
	}
	return row, true
}

// projectVideo is ChatFileVideo.
func projectVideo(raw any) (map[string]any, bool) {
	v, ok := raw.(map[string]any)
	if !ok {
		return nil, false
	}
	duration, ok := laxFloat(v["duration_seconds"])
	if !ok {
		return nil, false
	}
	out := map[string]any{"duration_seconds": duration}
	for _, key := range []string{"frame_times", "strip_times"} {
		if out[key], ok = videoTimes(v, key); !ok {
			return nil, false
		}
	}
	for _, key := range []string{"strip_file_id", "transcript"} {
		out[key] = ""
		if value, present := v[key]; present {
			if out[key], ok = value.(string); !ok {
				return nil, false
			}
		}
	}
	for _, key := range []string{"strip_columns", "strip_cell_width", "strip_cell_height"} {
		out[key] = int64(0)
		if value, present := v[key]; present {
			if out[key], ok = laxInt(value); !ok {
				return nil, false
			}
		}
	}
	return out, true
}

// videoTimes is a List[float] = [] field of ChatFileVideo.
func videoTimes(v map[string]any, key string) ([]any, bool) {
	list := []any{}
	value, present := v[key]
	if !present {
		return list, true
	}
	items, ok := value.([]any)
	if !ok {
		return nil, false
	}
	for _, item := range items {
		f, floatOK := laxFloat(item)
		if !floatOK {
			return nil, false
		}
		list = append(list, f)
	}
	return list, true
}

// projectMemories is memories: List[MessageConversation] = [].
func projectMemories(fields map[string]any) ([]any, bool) {
	raw, present := fields["memories"]
	if !present {
		return []any{}, true
	}
	items, ok := raw.([]any)
	if !ok {
		return nil, false
	}
	out := make([]any, 0, len(items))
	for _, item := range items {
		memory, ok := item.(map[string]any)
		if !ok {
			return nil, false
		}
		id, idOK := memory["id"].(string)
		structured, sOK := memory["structured"].(map[string]any)
		created, cOK := pyDatetime(memory["created_at"])
		if !idOK || !sOK || !cOK {
			return nil, false
		}
		title, tOK := structured["title"].(string)
		emoji, eOK := structured["emoji"].(string)
		if !tOK || !eOK {
			return nil, false
		}
		out = append(out, map[string]any{"id": id, "structured": map[string]any{"title": title, "emoji": emoji},
			"created_at": created})
	}
	return out, true
}

// projectChart is chart_data: Optional[Union[ChartData, dict]]. Pydantic's smart union takes
// ChartData when the value validates strictly, and otherwise keeps the dict as stored.
func projectChart(raw any) (any, bool) {
	if raw == nil {
		return nil, true
	}
	data, ok := raw.(map[string]any)
	if !ok {
		return nil, false
	}
	if chart, ok := strictChart(data); ok {
		return chart, true
	}
	return pyValue(data), true
}

func strictChart(data map[string]any) (map[string]any, bool) {
	kind, kindOK := data["chart_type"].(string)
	title, titleOK := data["title"].(string)
	x, xOK := optionalText2(data, "x_label")
	y, yOK := optionalText2(data, "y_label")
	sets, setsOK := data["datasets"].([]any)
	if !kindOK || kind != "line" && kind != "bar" || !titleOK || !xOK || !yOK || !setsOK {
		return nil, false
	}
	outSets := make([]any, 0, len(sets))
	for _, item := range sets {
		set, ok := chartDataset(item)
		if !ok {
			return nil, false
		}
		outSets = append(outSets, set)
	}
	return map[string]any{"chart_type": kind, "title": title, "x_label": x, "y_label": y, "datasets": outSets}, true
}

// chartDataset is ChartDataset, its points' values floats.
func chartDataset(item any) (map[string]any, bool) {
	set, ok := item.(map[string]any)
	if !ok {
		return nil, false
	}
	label, labelOK := set["label"].(string)
	color, colorOK := optionalText2(set, "color")
	points, pointsOK := set["data_points"].([]any)
	if !labelOK || !colorOK || !pointsOK {
		return nil, false
	}
	outPoints := make([]any, 0, len(points))
	for _, p := range points {
		point, pointOK := p.(map[string]any)
		if !pointOK {
			return nil, false
		}
		pl, plOK := point["label"].(string)
		var value float64
		switch n := point["value"].(type) {
		case int64:
			value = float64(n)
		case float64:
			value = n
		default:
			return nil, false
		}
		if !plOK {
			return nil, false
		}
		outPoints = append(outPoints, map[string]any{"label": pl, "value": apix.Float(value)})
	}
	return map[string]any{"label": label, "data_points": outPoints, "color": color}, true
}

// optionalText2 is a strict Optional[str] that defaults to None.
func optionalText2(fields map[string]any, name string) (any, bool) {
	value, present := fields[name]
	if !present || value == nil {
		return nil, true
	}
	text, ok := value.(string)
	return text, ok
}

// pyValue renders stored values as FastAPI does: a float keeps its ".0".
func pyValue(value any) any {
	switch v := value.(type) {
	case float64:
		return apix.Float(v)
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = pyValue(item)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = pyValue(item)
		}
		return out
	default:
		return v
	}
}

// laxFloat is a lax Pydantic float: a number, or a string that parses as one.
func laxFloat(value any) (apix.Float, bool) {
	switch v := value.(type) {
	case int64:
		return apix.Float(v), true
	case float64:
		return apix.Float(v), true
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return apix.Float(f), err == nil
	}
	return 0, false
}

// laxInt is a lax Pydantic int: an integer, a whole float, or an integer string.
func laxInt(value any) (int64, bool) {
	switch v := value.(type) {
	case int64:
		return v, true
	case float64:
		if v == math.Trunc(v) && math.Abs(v) < 1<<63 {
			return int64(v), true
		}
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		return n, err == nil
	}
	return 0, false
}
