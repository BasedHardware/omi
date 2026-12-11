// Package rules holds the folder unit's decisions as pure functions: what a stored folder
// document means, which requests are refused, and what a move does to the folder counts.
// Nothing here reads a clock, a store or the network.
package rules

import (
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Wire defaults of backend/models/folder.py Folder.
const (
	DefaultColor = "#6B7280"
	// WireDefaultIcon is what a stored folder with no icon field is served as.
	WireDefaultIcon = "folder"
	// CreateDefaultIcon is what a created folder gets when the request names no icon.
	CreateDefaultIcon = "📁"
	maxName           = 100
	maxDescription    = 500
)

// Folder is one valid folder, as the wire model backend/models/folder.py Folder accepts it.
type Folder struct {
	ID                string
	Name              string
	Description       *string
	Color             string
	Icon              string
	CreatedAt         time.Time
	UpdatedAt         time.Time
	Order             int64
	IsDefault         bool
	IsSystem          bool
	CategoryMapping   *string
	ConversationCount int64
}

// FromStored reads a stored folder document the way the Python wire model validates it. It
// returns the names of the fields that make the document unservable; a folder is valid when
// that list is empty. An absent optional field takes the model's default, a present field of
// the wrong type is invalid, and nothing is repaired.
func FromStored(id string, fields map[string]any) (Folder, []string) {
	folder := Folder{ID: id, Color: DefaultColor, Icon: WireDefaultIcon}
	var invalid []string
	check := func(name string, ok bool) {
		if !ok {
			invalid = append(invalid, name)
		}
	}
	name, isText := fields["name"].(string)
	folder.Name = name
	check("name", isText && inLength(name, 1, maxName))
	var ok bool
	folder.Description, ok = optionalText(fields, "description", maxDescription)
	check("description", ok)
	folder.Color, ok = textOr(fields, "color", DefaultColor)
	check("color", ok)
	folder.Icon, ok = textOr(fields, "icon", WireDefaultIcon)
	check("icon", ok)
	folder.CreatedAt, ok = fields["created_at"].(time.Time)
	check("created_at", ok)
	folder.UpdatedAt, ok = fields["updated_at"].(time.Time)
	check("updated_at", ok)
	folder.Order, ok = intOr(fields, "order")
	check("order", ok)
	folder.IsDefault, ok = boolOr(fields, "is_default")
	check("is_default", ok)
	folder.IsSystem, ok = boolOr(fields, "is_system")
	check("is_system", ok)
	folder.CategoryMapping, ok = optionalText(fields, "category_mapping", math.MaxInt)
	check("category_mapping", ok)
	folder.ConversationCount, ok = intOr(fields, "conversation_count")
	check("conversation_count", ok)
	return folder, invalid
}

func inLength(text string, low, high int) bool {
	n := utf8.RuneCountInString(text)
	return n >= low && n <= high
}

func optionalText(fields map[string]any, name string, limit int) (*string, bool) {
	value, present := fields[name]
	if !present || value == nil {
		return nil, true
	}
	text, ok := value.(string)
	if !ok || utf8.RuneCountInString(text) > limit {
		return nil, false
	}
	return &text, true
}

func textOr(fields map[string]any, name, fallback string) (string, bool) {
	value, present := fields[name]
	if !present {
		return fallback, true
	}
	text, ok := value.(string)
	return text, ok
}

func intOr(fields map[string]any, name string) (int64, bool) {
	value, present := fields[name]
	if !present {
		return 0, true
	}
	return LaxInt(value)
}

func boolOr(fields map[string]any, name string) (bool, bool) {
	value, present := fields[name]
	if !present {
		return false, true
	}
	return LaxBool(value)
}

// LaxInt is the Python model's integer coercion: an integer, a float with no fraction, a
// boolean, or a decimal string. Null is not an integer.
func LaxInt(value any) (int64, bool) {
	switch number := value.(type) {
	case int64:
		return number, true
	case int:
		return int64(number), true
	case float64:
		if number != math.Trunc(number) || math.IsInf(number, 0) || math.Abs(number) >= 1<<63 {
			return 0, false
		}
		return int64(number), true
	case bool:
		if number {
			return 1, true
		}
		return 0, true
	case string:
		return decimalInt(strings.TrimSpace(number))
	default:
		return 0, false
	}
}

// Pydantic permits separators between decimal digits and a zero fractional part.
func decimalInt(value string) (int64, bool) {
	whole, fraction, dot := strings.Cut(value, ".")
	if dot && (fraction == "" || strings.Trim(fraction, "0") != "") {
		return 0, false
	}
	if strings.Contains(whole, "_") {
		for i, r := range whole {
			if r == '_' && (i == 0 || i+1 == len(whole) || !digit(whole[i-1]) || !digit(whole[i+1])) {
				return 0, false
			}
		}
		whole = strings.ReplaceAll(whole, "_", "")
	}
	parsed, err := strconv.ParseInt(whole, 10, 64)
	return parsed, err == nil
}

func digit(c byte) bool { return c >= '0' && c <= '9' }

// LaxBool is the Python model's boolean coercion: a boolean, 0 or 1, or one of the words
// the model accepts. Null is not a boolean.
func LaxBool(value any) (bool, bool) {
	switch flag := value.(type) {
	case bool:
		return flag, true
	case int64:
		return flag == 1, flag == 0 || flag == 1
	case float64:
		return flag == 1, flag == 0 || flag == 1
	case string:
		switch strings.ToLower(flag) {
		case "1", "on", "t", "true", "y", "yes":
			return true, true
		case "0", "off", "f", "false", "n", "no":
			return false, true
		}
	}
	return false, false
}

// Truthy is Python truthiness of a stored value: null, false, zero, the empty string and an
// empty container are false; everything else is true.
func Truthy(value any) bool {
	switch stored := value.(type) {
	case nil:
		return false
	case bool:
		return stored
	case int64:
		return stored != 0
	case float64:
		return stored != 0
	case string:
		return stored != ""
	case []any:
		return len(stored) != 0
	case map[string]any:
		return len(stored) != 0
	default:
		return true
	}
}

// WireTime formats a timestamp as the Python API does: UTC, a Z suffix, and six fractional
// digits only when the microseconds are not zero.
func WireTime(at time.Time) string {
	at = at.UTC()
	text := at.Format("2006-01-02T15:04:05")
	if micro := at.Nanosecond() / 1000; micro != 0 {
		text += "." + leftPad(strconv.Itoa(micro), 6)
	}
	return text + "Z"
}

func leftPad(digits string, width int) string {
	if len(digits) >= width {
		return digits
	}
	return strings.Repeat("0", width-len(digits)) + digits
}
