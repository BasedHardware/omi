package pilot

// memoryWire is the universal memory contract a released client reads
// (models/memories.py MemoryDB through memory_list_response). Field order is Python's
// alphabetical dump; a historical row fills the fields it has and the rest are the
// contract's defaults.
type memoryWire struct {
	AppID                any            `json:"app_id"`
	Arguments            map[string]any `json:"arguments"`
	Body                 any            `json:"body"`
	CanonicalMemoryID    any            `json:"canonical_memory_id"`
	CaptureConfidence    any            `json:"capture_confidence"`
	CaptureContext       any            `json:"capture_context"`
	CaptureDeviceIDs     []string       `json:"capture_device_ids"`
	Category             string         `json:"category"`
	Content              string         `json:"content"`
	ConversationID       any            `json:"conversation_id"`
	CreatedAt            string         `json:"created_at"`
	CurationWeight       int            `json:"curation_weight"`
	DataProtectionLevel  any            `json:"data_protection_level"`
	Durability           any            `json:"durability"`
	Edited               bool           `json:"edited"`
	Evidence             []any          `json:"evidence"`
	ExtractedAt          any            `json:"extracted_at"`
	Headline             any            `json:"headline"`
	ID                   string         `json:"id"`
	IntentBacked         bool           `json:"intent_backed"`
	InvalidAt            any            `json:"invalid_at"`
	IsBaseline           bool           `json:"is_baseline"`
	IsDismissed          bool           `json:"is_dismissed"`
	IsLocked             bool           `json:"is_locked"`
	IsRead               bool           `json:"is_read"`
	KGExtracted          bool           `json:"kg_extracted"`
	Kind                 any            `json:"kind"`
	Layer                string         `json:"layer"`
	LedgerSchemaVersion  any            `json:"ledger_schema_version"`
	LedgerStatus         any            `json:"ledger_status"`
	ManuallyAdded        bool           `json:"manually_added"`
	MemoryID             string         `json:"memory_id"`
	MemoryTier           string         `json:"memory_tier"`
	ObjectEntityIDs      []string       `json:"object_entity_ids"`
	Predicate            any            `json:"predicate"`
	PrimaryCaptureDevice any            `json:"primary_capture_device"`
	Qualifiers           map[string]any `json:"qualifiers"`
	Reviewed             bool           `json:"reviewed"`
	Scoring              any            `json:"scoring"`
	Slot                 any            `json:"slot"`
	SourceAt             any            `json:"source_at"`
	SubjectAttribution   string         `json:"subject_attribution"`
	SubjectEntityID      any            `json:"subject_entity_id"`
	SubjectScope         any            `json:"subject_scope"`
	SupersededBy         any            `json:"superseded_by"`
	Tags                 []string       `json:"tags"`
	TriggerCondition     map[string]any `json:"trigger_condition"`
	UID                  string         `json:"uid"`
	UncertaintyReasons   []string       `json:"uncertainty_reasons"`
	UpdatedAt            string         `json:"updated_at"`
	UserReview           *bool          `json:"user_review"`
	ValidAt              any            `json:"valid_at"`
	ValidTo              any            `json:"valid_to"`
	Veracity             any            `json:"veracity"`
	Visibility           string         `json:"visibility"`
	WriteReason          any            `json:"write_reason"`
}

// historicalWire adapts a historical row: it is long-term memory with no canonical ledger
// state and an unknown subject.
func historicalWire(m Memory) memoryWire {
	tags := m.Tags
	if tags == nil {
		tags = []string{}
	}
	return memoryWire{
		Arguments: map[string]any{}, CaptureDeviceIDs: []string{}, Category: m.Category, Content: m.Content,
		CreatedAt: pythonTime(m.CreatedAt), Edited: m.Edited, Evidence: []any{}, ID: m.ID, IsLocked: m.Locked,
		Layer: "long_term", ManuallyAdded: m.ManuallyAdded, MemoryID: m.ID, MemoryTier: "long_term",
		ObjectEntityIDs: []string{}, Qualifiers: map[string]any{}, Reviewed: m.Reviewed,
		SubjectAttribution: "unknown", Tags: tags, TriggerCondition: map[string]any{}, UID: m.UID,
		UncertaintyReasons: []string{}, UpdatedAt: pythonTime(m.UpdatedAt), UserReview: m.UserReview,
		Visibility: m.Visibility,
	}
}
