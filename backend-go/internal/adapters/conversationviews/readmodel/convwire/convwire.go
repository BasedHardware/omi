// Package convwire writes a served conversation row as the JSON body Python's
// GET /v1/conversations and GET /v1/conversations/{id} send (SCA-9191).
//
// Python returns a dict and FastAPI validates it into models.conversation.Conversation, then
// writes it with Pydantic's Rust serializer (the dump_json fast path; response_model,
// no custom response class). This package does both steps over the row map: it validates
// each field the way Pydantic's lax mode does for the Go types docstore decodes, runs the
// model's own validators and serializers, and writes the bytes. The field table in
// schema_gen.go is generated from the Python models by testdata/oracle.py.
//
// It fails closed. A row Python would reject answers ErrInvalid (Python answers 500). A value
// whose Pydantic behaviour this package has not proven against the oracle answers
// ErrUnproven, never a guess, because the first client to parse a wrong type crashes.
//
// Input values must be what docstore decodes: nil, bool, string, int, int64, float64,
// time.Time, []byte, map[string]any and []any. A time.Time is always an aware datetime; a
// Python naive datetime exists here only as a string without an offset.
package convwire

import (
	"cmp"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// ErrInvalid marks a row Pydantic rejects: Python answers 500 for it.
var ErrInvalid = errors.New("convwire: Pydantic rejects the row")

// ErrUnproven marks a value whose Python serialization this package does not reproduce.
var ErrUnproven = errors.New("convwire: unproven value")

func invalid(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrInvalid, fmt.Sprintf(format, args...))
}

func unproven(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrUnproven, fmt.Sprintf(format, args...))
}

// Encode writes one row as the response_model=Conversation body.
func Encode(s readmodel.Served, onDamage func()) (json.RawMessage, error) {
	var b strings.Builder
	if err := newEncoder(onDamage).encodeRow(&b, s); err != nil {
		return nil, err
	}
	return json.RawMessage(b.String()), nil
}

// EncodePreview applies the detail model and serializers before selecting the
// display fields allowed on a transcript_unavailable failure.
func EncodePreview(s readmodel.Served, onDamage func()) (json.RawMessage, error) {
	o, err := newEncoder(onDamage).validateModel("Conversation", map[string]any(s))
	if err != nil {
		return nil, err
	}
	tree, err := serializeModel(o)
	if err != nil {
		return nil, err
	}
	preview := newJobj()
	for _, key := range []string{"id", "created_at", "started_at", "finished_at", "source", "status", "discarded", "structured", "apps_results"} {
		preview.put(key, tree.get(key))
	}
	preview.put("transcript_unavailable", true)
	var b strings.Builder
	if err := writeJSON(&b, preview); err != nil {
		return nil, err
	}
	return json.RawMessage(b.String()), nil
}

// EncodeList writes rows as the response_model=List[Conversation] body. One bad row fails the
// whole page, as it does in Python.
func EncodeList(rows []readmodel.Served, onDamage func()) (json.RawMessage, error) {
	return encodeList(rows, false, onDamage)
}

// EncodeCompactList writes rows as get_conversations answers X-Omi-Home-List-Transcript: 1
// while OMI_INDEXED_LIST_READS_ENABLED is on (routers/conversations.py, preserve_unknown):
// JSONResponse([ConversationListRow(**row).model_dump(mode='json')]). An unlocked row served
// without transcript_segments omits transcript_segments and transcript_segments_compressed,
// and floats are written as json.dumps writes them. It refuses a row carrying
// home_list_transcript_evidence, which only Python's certified-owner read attaches.
func EncodeCompactList(rows []readmodel.Served, onDamage func()) (json.RawMessage, error) {
	return encodeList(rows, true, onDamage)
}

func encodeList(rows []readmodel.Served, compact bool, onDamage func()) (json.RawMessage, error) {
	var b strings.Builder
	e := newEncoder(onDamage)
	b.WriteByte('[')
	for i, row := range rows {
		if i > 0 {
			b.WriteByte(',')
		}
		if err := e.encode(&b, row, compact); err != nil {
			return nil, fmt.Errorf("row %d: %w", i, err)
		}
	}
	b.WriteByte(']')
	return json.RawMessage(b.String()), nil
}

// encoder holds each model table once per Encode or EncodeList call: the tables are built
// by functions, because the package keeps no globals.
type encoder struct {
	onDamage func()
	models   map[string]*model
	defaults map[string]any
}

func newEncoder(onDamage func()) *encoder {
	return &encoder{onDamage: onDamage, models: map[string]*model{}, defaults: map[string]any{}}
}

// defaultValue decodes a field default once per call. Defaults are never mutated after
// validation, so one value serves every row.
func (e *encoder) defaultValue(text string) (any, error) {
	if v, ok := e.defaults[text]; ok {
		return v, nil
	}
	v, err := decodeDefault(text)
	if err == nil {
		e.defaults[text] = v
	}
	return v, err
}

func (e *encoder) schema(name string) *model {
	m, ok := e.models[name]
	if !ok {
		m = modelSchema(name)
		e.models[name] = m
	}
	return m
}

func (e *encoder) encodeRow(b *strings.Builder, s readmodel.Served) error {
	return e.encode(b, s, false)
}

func (e *encoder) encode(b *strings.Builder, s readmodel.Served, compact bool) error {
	if s == nil {
		return invalid("row is None")
	}
	_, evidence := s["home_list_transcript_evidence"]
	if compact && evidence {
		return unproven("home_list_transcript_evidence")
	}
	o, err := e.validateModel("Conversation", map[string]any(s))
	if err != nil {
		return err
	}
	tree, err := serializeModel(o)
	if err != nil {
		return err
	}
	if !compact {
		return writeJSON(b, tree)
	}
	// ConversationListRow._serialize_list_row: the router marks a row whose transcript is
	// unloaded (not is_locked and no transcript_segments key), and the serializer drops both.
	if _, loaded := s["transcript_segments"]; !loaded && o.vals["is_locked"] != true {
		tree.pop("transcript_segments")
		tree.pop("transcript_segments_compressed")
	}
	return writeJSON(b, pyFloats(tree))
}

// kind is a Pydantic core type.
type kind uint8

const (
	kindStr kind = iota + 1
	kindInt
	kindFloat
	kindBool
	kindDatetime
	kindAny
	kindDict
	kindList
	kindOptional
	kindLiteral
	kindModel
)

// typ is one field annotation with its constraints.
type typ struct {
	kind     kind
	elem     *typ
	model    string
	lits     []any // string or int64
	enum     bool
	missing  string // the member an Enum._missing_ answers for any other string
	aware    bool
	strict   bool
	strip    bool
	finite   bool
	minLen   int
	maxLen   int
	ge, le   *float64
	pattern  string
	before   string // a named BeforeValidator
	boundMax int
	boundMin int
}

// field is one model field: its type, default and exclusion.
type field struct {
	name     string
	t        *typ
	required bool
	def      string // JSON of the default
	defNow   bool   // default_factory reads the wall clock
	exclude  bool
}

// model is one Pydantic model's field table and the Python hooks it declares.
type model struct {
	name        string
	forbidExtra bool
	hooks       []string
	fields      []field
}

// none is Python's None: a value, written as null.
func none() any { return nil }

func ptr(f float64) *float64 { return new(f) }

// obj is a validated model instance: field values and the names Pydantic counts as set.
type obj struct {
	m    *model
	vals map[string]any
	set  map[string]bool
}

func (e *encoder) validateModel(name string, raw any) (*obj, error) {
	m := e.schema(name)
	if m == nil {
		return nil, unproven("model %s", name)
	}
	data, ok := raw.(map[string]any)
	if !ok {
		if err := checkGoType(raw); err != nil {
			return nil, err
		}
		return nil, invalid("%s: not a mapping", name)
	}
	for _, hook := range m.hooks {
		if !ported(name + "." + hook) {
			return nil, unproven("hook %s.%s", name, hook)
		}
	}
	data, err := beforeModel(name, data, e.onDamage)
	if err != nil {
		return nil, err
	}
	o := &obj{m: m, vals: make(map[string]any, len(m.fields)), set: map[string]bool{}}
	known := make(map[string]bool, len(m.fields))
	for i := range m.fields {
		f := &m.fields[i]
		known[f.name] = true
		if err := e.validateField(o, f, data); err != nil {
			return nil, err
		}
	}
	if m.forbidExtra {
		for key := range data {
			if !known[key] {
				return nil, invalid("%s: extra key %q", name, key)
			}
		}
	}
	if err := e.afterModel(o); err != nil {
		return nil, err
	}
	return o, nil
}

func (e *encoder) validateField(o *obj, f *field, data map[string]any) error {
	raw, present := data[f.name]
	if !present {
		switch {
		case f.required:
			return invalid("%s.%s: missing", o.m.name, f.name)
		case f.defNow:
			return unproven("%s.%s: Python fills it from the wall clock", o.m.name, f.name)
		}
		v, err := e.defaultValue(f.def)
		if err != nil {
			return err
		}
		o.vals[f.name] = v
		return nil
	}
	o.set[f.name] = true
	if skipValidation(o.m.name, f.name) {
		return nil
	}
	raw, err := e.beforeField(o.m.name, f.name, raw)
	if err != nil {
		return err
	}
	v, err := e.validate(f.t, raw)
	if err != nil {
		return fmt.Errorf("%s.%s: %w", o.m.name, f.name, err)
	}
	v, err = afterField(o.m.name, f.name, v)
	if err != nil {
		return err
	}
	o.vals[f.name] = v
	return nil
}

func decodeDefault(text string) (any, error) {
	dec := json.NewDecoder(strings.NewReader(text))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, unproven("default %q", text)
	}
	switch d := v.(type) {
	case json.Number:
		if i, err := d.Int64(); err == nil {
			return i, nil
		}
		f, err := d.Float64()
		if err != nil {
			return nil, unproven("default %q", text)
		}
		return f, nil
	case []any:
		if len(d) != 0 {
			return nil, unproven("non-empty list default %q", text)
		}
		return []any{}, nil
	case map[string]any:
		return nil, unproven("dict default %q", text)
	}
	return v, nil
}

// EncodeMedia validates standalone owner media with the same nested models
// as detail. Provider rows are sorted stably, including ties across pages.
func EncodeMedia(rows []map[string]any, photos bool) ([]json.RawMessage, error) {
	modelName := "TranscriptSegment"
	if photos {
		modelName = "ConversationPhoto"
	}
	e := newEncoder(nil)
	models := make([]*obj, 0, len(rows))
	for _, row := range rows {
		o, err := e.validateModel(modelName, row)
		if err != nil {
			return nil, err
		}
		models = append(models, o)
	}
	if !photos {
		slices.SortStableFunc(models, func(a, b *obj) int {
			x, _ := number(a.vals["start"])
			y, _ := number(b.vals["start"])
			return cmp.Compare(x, y)
		})
	}
	result := make([]json.RawMessage, 0, len(models))
	for _, o := range models {
		tree, err := serializeModel(o)
		if err != nil {
			return nil, err
		}
		var b strings.Builder
		if err := writeJSON(&b, tree); err != nil {
			return nil, err
		}
		result = append(result, json.RawMessage(b.String()))
	}
	return result, nil
}
