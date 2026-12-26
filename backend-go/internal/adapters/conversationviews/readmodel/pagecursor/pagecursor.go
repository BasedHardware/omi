// Package pagecursor mints and checks the conversation list's signed page cursors exactly as
// Python's utils/conversation_page_cursor.py does, so a cursor minted by either runtime is
// accepted by the other during a mixed rollout (SCA-9191, component C5).
//
// A token is base64url(HMAC-SHA256(secret, "conversation-list-cursor-v1:" + payload) + payload),
// unpadded. The payload is Python's json.dumps(sort_keys=True, separators=(',', ':')):
//
//	{"id":"<doc id>","issued":<unix seconds>,"scope":"<sha256 hex>","ts":"<RFC 3339 UTC>","v":1}
//
// The scope is sha256 of the query's filter dict, rendered by json.dumps(sort_keys=True,
// default=str): a cursor is accepted only by the query that issued it.
package pagecursor

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// ErrInvalid is every decode failure; Python raises one ValueError for all of them.
var ErrInvalid = errors.New("invalid or expired conversation cursor")

// ErrUnavailable is an encode without a signing secret (Python: "cursor signing unavailable").
var ErrUnavailable = errors.New("cursor signing unavailable")

const (
	domain   = "conversation-list-cursor-v1:"
	maxToken = 4096
	maxIDLen = 1500
	maxSkew  = 60 // seconds an issuer's clock may run ahead
)

// Codec signs and checks cursors. secret is the ENCRYPTION_SECRET bytes; ttl is
// FSR_CONVERSATION_CURSOR_TTL_SECONDS (Python: max(1, int(value)), default 3600 s).
type Codec struct {
	secret []byte
	ttl    time.Duration
}

// New returns a Codec. An empty secret makes Encode fail and Decode reject, as in Python.
func New(secret []byte, ttl time.Duration) Codec {
	return Codec{secret: secret, ttl: ttl}
}

func (c Codec) sign(payload []byte) []byte {
	mac := hmac.New(sha256.New, c.secret)
	mac.Write([]byte(domain))
	mac.Write(payload)
	return mac.Sum(nil)
}

// Encode mints a cursor for the row at p. issued is the caller's clock (Python: int(time.time())).
// The stamp is the Firestore DatetimeWithNanoseconds.rfc3339() form Python writes for a stored
// created_at, so a Go-minted token is byte-equal to Python's for the same inputs.
func (c Codec) Encode(p readmodel.Position, scope string, issued time.Time) (string, error) {
	if len(c.secret) == 0 {
		return "", ErrUnavailable
	}
	var b strings.Builder
	b.WriteString(`{"id":` + pyQuote(p.ID))
	b.WriteString(`,"issued":` + strconv.FormatInt(issued.Unix(), 10))
	b.WriteString(`,"scope":` + pyQuote(scope))
	b.WriteString(`,"ts":` + pyQuote(rfc3339Nanos(p.CreatedAt)))
	b.WriteString(`,"v":1}`)
	payload := []byte(b.String())
	return base64.RawURLEncoding.EncodeToString(append(c.sign(payload), payload...)), nil
}

// Decode checks token against scope at now and returns its position, or ErrInvalid.
func (c Codec) Decode(token, scope string, now time.Time) (readmodel.Position, error) {
	packed, ok := unpack(token)
	if !ok || len(c.secret) == 0 || len(packed) < sha256.Size ||
		!hmac.Equal(packed[:sha256.Size], c.sign(packed[sha256.Size:])) {
		return readmodel.Position{}, ErrInvalid
	}
	var data map[string]any
	dec := json.NewDecoder(bytes.NewReader(packed[sha256.Size:]))
	dec.UseNumber()
	if dec.Decode(&data) != nil || !atEOF(dec) || data == nil || !isOne(data["v"]) || data["scope"] != scope {
		return readmodel.Position{}, ErrInvalid
	}
	if !c.fresh(data, now) {
		return readmodel.Position{}, ErrInvalid
	}
	id, ok := data["id"].(string)
	if !ok || id == "" || strings.Contains(id, "/") || id == "." || id == ".." || len(id) > maxIDLen {
		return readmodel.Position{}, ErrInvalid
	}
	stamp, ok := data["ts"].(string)
	if !ok {
		return readmodel.Position{}, ErrInvalid
	}
	at, ok := parseRFC3339(strings.TrimSuffix(stamp, "+00:00"), strings.HasSuffix(stamp, "+00:00"))
	if !ok {
		return readmodel.Position{}, ErrInvalid
	}
	return readmodel.Position{CreatedAt: at, ID: id}, nil
}

// unpack is Python's length check and b64decode(token + padding, altchars=b'-_', validate=True).
// altchars translates '-' and '_' and keeps '+' and '/', so both alphabets are accepted.
func unpack(token string) ([]byte, bool) {
	n := utf8.RuneCountInString(token)
	if n == 0 || n > maxToken {
		return nil, false
	}
	s := token + strings.Repeat("=", (4-n%4)%4)
	body := strings.TrimRight(s, "=")
	if len(s)-len(body) > 2 {
		return nil, false
	}
	for i := 0; i < len(body); i++ {
		ch := body[i]
		if !isBase64(ch) {
			return nil, false
		}
	}
	s = strings.NewReplacer("-", "+", "_", "/").Replace(s)
	packed, err := base64.StdEncoding.DecodeString(s)
	return packed, err == nil
}

// atEOF is json.loads refusing extra data after the document.
func atEOF(dec *json.Decoder) bool {
	_, err := dec.Token()
	return errors.Is(err, io.EOF)
}

func isBase64(ch byte) bool {
	return ch >= 'A' && ch <= 'Z' || ch >= 'a' && ch <= 'z' || ch >= '0' && ch <= '9' || strings.IndexByte("+/-_", ch) >= 0
}

// isOne is Python's data.get('v') == 1, which 1.0 and True also satisfy.
func isOne(v any) bool {
	switch v := v.(type) {
	case bool:
		return v
	case json.Number:
		f, err := v.Float64()
		return err == nil && f == 1
	}
	return false
}

// fresh is Python's expiry check. A non-integer issued gives age -1, which passes (Python's rule).
func (c Codec) fresh(data map[string]any, now time.Time) bool {
	raw, ok := data["issued"]
	if !ok {
		return false
	}
	age := -1.0
	if n, ok := raw.(json.Number); ok && !strings.ContainsAny(n.String(), ".eE") {
		issued, err := strconv.ParseFloat(n.String(), 64)
		if err != nil {
			return false
		}
		age = float64(now.Unix()) - issued + float64(now.Nanosecond())/1e9
	}
	return age >= -maxSkew && age <= c.ttl.Seconds()
}

// rfc3339Nanos is DatetimeWithNanoseconds.rfc3339(): six zero digits for a whole second,
// else the nine nanosecond digits without trailing zeros.
func rfc3339Nanos(t time.Time) string {
	t = t.UTC()
	base := t.Format("2006-01-02T15:04:05")
	if t.Nanosecond() == 0 {
		return base + ".000000Z"
	}
	return base + "." + strings.TrimRight(fmt.Sprintf("%09d", t.Nanosecond()), "0") + "Z"
}

// parseRFC3339 is DatetimeWithNanoseconds.from_rfc3339 after Python's '+00:00' to 'Z' rewrite
// (zulu reports that rewrite). Its pattern is anchored at the start only, so text after the Z
// is ignored, as Python's re.match does.
func parseRFC3339(s string, zulu bool) (time.Time, bool) {
	if zulu {
		s += "Z"
	}
	if len(s) < 20 {
		return time.Time{}, false
	}
	bare, rest := s[:19], s[19:]
	if !digitsAt(bare, 0, 4) || !digitsAt(bare, 5, 7) || !digitsAt(bare, 8, 10) || !digitsAt(bare, 11, 13) ||
		!digitsAt(bare, 14, 16) || !digitsAt(bare, 17, 19) {
		return time.Time{}, false
	}
	at, err := time.Parse("2006-01-02T15:04:05", bare)
	if err != nil || at.Year() < 1 {
		return time.Time{}, false
	}
	nanos := 0
	if rest[0] == '.' {
		end := 1
		for end < len(rest) && end <= 9 && rest[end] >= '0' && rest[end] <= '9' {
			end++
		}
		if end == 1 {
			return time.Time{}, false
		}
		for _, d := range rest[1:end] + strings.Repeat("0", 10-end) {
			nanos = nanos*10 + int(d-'0')
		}
		rest = rest[end:]
	}
	if rest == "" || rest[0] != 'Z' {
		return time.Time{}, false
	}
	return at.Add(time.Duration(nanos)), true
}

func digitsAt(s string, from, to int) bool {
	for i := from; i < to; i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}

// Scope is Python's query_scope: sha256 hex of json.dumps(d, sort_keys=True, default=str).
func Scope(d readmodel.ScopeDict) string {
	sum := sha256.Sum256([]byte(dumps(d)))
	return hex.EncodeToString(sum[:])
}

// ListScope is the filter dict _collect_visible_conversation_page hashes for a list read made
// by get_conversations_without_photos: uid, sort_field and include_discarded, then its
// cursor_filters, then home_list_visible for an indexed read. branch is "" (no Home branch),
// "recent" or "tail"; cutoff is the owner's certified Home cutoff, set with branch.
// A naive start or end date is rendered here as str(datetime) without an offset.
func ListScope(r readmodel.ListRequest, indexedHome bool, branch string, cutoff *time.Time) readmodel.ScopeDict {
	d := readmodel.ScopeDict{
		"uid":               r.Owner,
		"sort_field":        "created_at",
		"include_discarded": r.IncludeDiscarded,
		"statuses":          list(r.Statuses),
		"sources":           list(r.Sources),
		"start_date":        dateValue(r.Start, r.StartNaive),
		"end_date":          dateValue(r.End, r.EndNaive),
		"categories":        nil,
		"folder_id":         nil,
		"starred":           nil,
	}
	if r.FolderID != nil {
		d["folder_id"] = *r.FolderID
	}
	if r.Starred != nil {
		d["starred"] = *r.Starred
	}
	if branch != "" {
		d["home_branch"] = branch
		d["home_cutoff"] = dateValue(cutoff, false)
	}
	if indexedHome {
		d["home_list_visible"] = true
	}
	return d
}

func list(v []string) []string {
	if v == nil {
		return []string{}
	}
	return v
}

func dateValue(t *time.Time, naive bool) any {
	switch {
	case t == nil:
		return nil
	case naive:
		return pyDatetime(*t, true)
	default:
		return *t
	}
}

// dumps is json.dumps(d, sort_keys=True, default=str) for ScopeDict's value set.
func dumps(d readmodel.ScopeDict) string {
	keys := make([]string, 0, len(d))
	for k := range d {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	parts := make([]string, len(keys))
	for i, k := range keys {
		parts[i] = pyQuote(k) + ": " + dumpValue(d[k])
	}
	return "{" + strings.Join(parts, ", ") + "}"
}

func dumpValue(v any) string {
	switch v := v.(type) {
	case nil:
		return "null"
	case bool:
		if v {
			return "true"
		}
		return "false"
	case int:
		return strconv.Itoa(v)
	case int64:
		return strconv.FormatInt(v, 10)
	case string:
		return pyQuote(v)
	case []string:
		parts := make([]string, len(v))
		for i, s := range v {
			parts[i] = pyQuote(s)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	case time.Time:
		return pyQuote(pyDatetime(v, false))
	default:
		// Outside ScopeDict's closed set: a scope no Python query hashes, so its cursors never match.
		return pyQuote(fmt.Sprint(v))
	}
}

// pyDatetime is str(datetime): "YYYY-MM-DD HH:MM:SS[.ffffff][+HH:MM[:SS]]", in t's own zone.
func pyDatetime(t time.Time, naive bool) string {
	s := t.Format("2006-01-02 15:04:05")
	if us := t.Nanosecond() / 1000; us != 0 {
		s += fmt.Sprintf(".%06d", us)
	}
	if naive {
		return s
	}
	_, off := t.Zone()
	sign := "+"
	if off < 0 {
		sign, off = "-", -off
	}
	s += fmt.Sprintf("%s%02d:%02d", sign, off/3600, off/60%60)
	if off%60 != 0 {
		s += fmt.Sprintf(":%02d", off%60)
	}
	return s
}

// pyQuote is json.dumps of a str with ensure_ascii=True: only printable ASCII is literal.
func pyQuote(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			switch {
			case r >= 0x20 && r <= 0x7e:
				b.WriteRune(r)
			case r < 0x10000:
				fmt.Fprintf(&b, `\u%04x`, r)
			default:
				r -= 0x10000
				fmt.Fprintf(&b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}
