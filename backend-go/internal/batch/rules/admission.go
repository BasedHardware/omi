package rules

import (
	"math"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	maxSiblings     = 128
	maxAudioSeconds = 7200
)

// AllowanceHold identifies custody retained until funded entitlement advances.
const AllowanceHold = "allowance_exhausted"

// NormalizeAdmission resolves the version-one defaults and validates the entire
// ordered set before any sibling can be prepared.
func NormalizeAdmission(upload Upload) (Upload, bool) {
	if upload.Format == 0 {
		upload.Format = 1
	}
	if !validUpload(upload) {
		return Upload{}, false
	}
	if upload.Binding.DataProtectionLevel == "" {
		upload.Binding.DataProtectionLevel = "standard"
	}
	seen := make(map[string]bool, len(upload.Units))
	units := make([]Unit, 0, len(upload.Units))
	for ordinal, unit := range upload.Units {
		unit = admissionDefaults(upload, unit)
		if unit.Ordinal != ordinal || seen[unit.Key.SegmentID] || !ValidUnit(unit) ||
			unit.Key.OwnerID != upload.OwnerID || unit.Key.Epoch != upload.Epoch ||
			unit.UploadID != upload.UploadID || unit.PrivacyGeneration != upload.PrivacyGeneration {
			return Upload{}, false
		}
		seen[unit.Key.SegmentID] = true
		units = append(units, unit)
	}
	upload.Units = units
	return upload, true
}

func validUpload(u Upload) bool {
	return u.Format == 1 && opaqueID(u.OwnerID, 256) && opaqueID(u.UploadID, 128) &&
		opaqueID(u.ContentID, 256) && optionalID(u.ConversationID) && u.Epoch > 0 &&
		u.PrivacyGeneration >= 0 && (u.Lane == FreshLane || u.Lane == BackfillLane) &&
		u.TotalFiles > 0 && len(u.Archive) == u.TotalFiles && validArchive(u.Archive) &&
		len(u.Units) > 0 && len(u.Units) <= maxSiblings && validBinding(u.Binding) && boundedText(u.UsagePeriod, 128)
}

func validArchive(archive []ObjectRef) bool {
	for _, object := range archive {
		if !ValidObject(object) {
			return false
		}
	}
	return true
}

func validBinding(b ProjectionBinding) bool {
	return boundedText(b.Source, 128) && boundedText(b.ClientDeviceID, 256) &&
		boundedText(b.ClientPlatform, 64) && boundedText(b.Language, 64) &&
		(b.DataProtectionLevel == "" || b.DataProtectionLevel == "standard" || b.DataProtectionLevel == "enhanced")
}

func admissionDefaults(u Upload, unit Unit) Unit {
	if unit.Format == 0 {
		unit.Format = u.Format
	}
	if unit.Key.OwnerID == "" {
		unit.Key.OwnerID = u.OwnerID
	}
	if unit.Key.Epoch == 0 {
		unit.Key.Epoch = u.Epoch
	}
	if unit.UploadID == "" {
		unit.UploadID = u.UploadID
	}
	if unit.Position.SegmentID == "" {
		unit.Position.SegmentID = unit.Key.SegmentID
	}
	if unit.Kind == "" {
		unit.Kind = Conversation
	}
	return unit
}

// ValidUnit checks immutable version-one audio and authority fields.
func ValidUnit(unit Unit) bool {
	return unit.Format == 1 && opaqueID(unit.Key.OwnerID, 256) && unit.Key.Epoch > 0 &&
		documentID(unit.Key.SegmentID) && unit.Position.SegmentID == unit.Key.SegmentID &&
		opaqueID(unit.UploadID, 128) && unit.PrivacyGeneration >= 0 && unit.Ordinal >= 0 &&
		finite(unit.Position.CaptureAt) && unit.Position.CaptureAt >= 0 &&
		finite(unit.DurationSeconds) && unit.DurationSeconds > 0 && unit.DurationSeconds <= maxAudioSeconds &&
		(unit.Kind == Conversation || unit.Kind == CaptureSpan) && unit.Priority <= Deep &&
		ValidObject(unit.Audio) && !unit.CustodyDeadline.IsZero() &&
		optionalID(unit.TargetConversationID) && optionalID(unit.CaptureSourceID) && validDependencies(unit.SourceConversationIDs) &&
		(unit.TimingStore == "" || unit.TimingStore == "batch" || unit.TimingStore == "sync") &&
		validRoute(unit) && boundedText(unit.Language, 64) && boundedText(unit.RouteReason, 128)
}

func validRoute(u Unit) bool {
	return (u.Route == Parakeet || u.Route == Silent || (u.Route == Provider && opaqueID(u.Recognizer, 128))) &&
		(u.Funding == Platform || u.Funding == AlreadyPaid || u.Funding == BYOK) &&
		boundedText(u.Recognizer, 128)
}

func validDependencies(ids []string) bool {
	if len(ids) > 256 {
		return false
	}
	for _, id := range ids {
		if !documentID(id) {
			return false
		}
	}
	return true
}

// ValidObject checks the bounds of a generation-pinned locator.
func ValidObject(object ObjectRef) bool {
	return object.URI != "" && boundedText(object.URI, 2048) && object.Generation > 0
}

func optionalID(id string) bool { return id == "" || documentID(id) }

func documentID(id string) bool {
	return utf8.RuneCountInString(id) <= 128 && opaqueID(id, 128*utf8.UTFMax)
}

func opaqueID(id string, maxLength int) bool {
	return id != "" && id != "." && id != ".." && boundedText(id, maxLength) && !strings.Contains(id, "/")
}

func boundedText(s string, limit int) bool {
	return len(s) <= limit && utf8.ValidString(s) && strings.IndexFunc(s, unicode.IsControl) < 0
}

func finite(v float64) bool { return !math.IsInf(v, 0) && !math.IsNaN(v) }

// DecideAdmission chooses one disposition for the full validated input. AlreadyPaid
// contains only receipts independently matched to the unit and original operation.
func DecideAdmission(in AdmissionInput, digest string) AdmissionDecision {
	return DecideAdmissionWithAliases(in, digest, nil)
}

// DecideAdmissionWithAliases consumes only aliases confirmed in the preparation transaction.
func DecideAdmissionWithAliases(in AdmissionInput, digest string, aliases map[string]AdmissionUnit) AdmissionDecision {
	upload, ok := NormalizeAdmission(in.Upload)
	if !ok || digest == "" {
		return AdmissionDecision{Disposition: Refused422}
	}
	if existing := in.Existing; existing != nil {
		return replayAdmission(*existing, digest)
	}
	if in.OwnKey {
		return AdmissionDecision{Disposition: Retry503}
	}
	units := make([]AdmissionUnit, 0, len(upload.Units))
	for _, unit := range upload.Units {
		if alias, found := aliases[unit.Key.SegmentID]; found {
			units = append(units, alias)
			continue
		}
		admitted, ok := admitUnit(unit, in)
		if !ok {
			return AdmissionDecision{Disposition: Retry503}
		}
		units = append(units, admitted)
	}
	return AdmissionDecision{Disposition: Accepted, UploadID: upload.UploadID, Digest: digest, Units: units}
}

func replayAdmission(existing AdmissionDecision, digest string) AdmissionDecision {
	if existing.Digest != digest {
		return AdmissionDecision{Disposition: Busy, UploadID: existing.UploadID}
	}
	if existing.Disposition == Accepted {
		existing.Disposition = CacheHit
	}
	return existing
}

func admitUnit(unit Unit, in AdmissionInput) (AdmissionUnit, bool) {
	if unit.Funding == BYOK {
		return AdmissionUnit{}, false
	}
	receipt, paid := in.AlreadyPaid[unit.Key.SegmentID]
	if paid && receipt.Operation != "" && ValidObject(receipt.Object) {
		return AdmissionUnit{Unit: unit, State: ResultReady, Result: &receipt}, true
	}
	if unit.Funding == AlreadyPaid {
		return AdmissionUnit{}, false
	}
	if unit.Route == Silent {
		return AdmissionUnit{Unit: unit, State: Held, Reason: "silent_receipt_missing"}, true
	}
	if in.Exhausted {
		if in.EntitlementGeneration <= 0 {
			return AdmissionUnit{}, false
		}
		return AdmissionUnit{Unit: unit, State: Held, Reason: AllowanceHold}, true
	}
	return AdmissionUnit{Unit: unit, State: Pending}, true
}
