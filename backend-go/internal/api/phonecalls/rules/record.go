package rules

// The data protection levels a phone number record is written at.
const (
	LevelStandard = "standard"
	LevelEnhanced = "enhanced"
)

// OwnerLevel is the level a new record takes from its owner's profile: the stored level
// when it is a non-empty string, otherwise enhanced. An owner with no profile document is
// enhanced.
func OwnerLevel(profileExists bool, stored any) string {
	level, isText := stored.(string)
	if !profileExists || !isText || level == "" {
		return LevelEnhanced
	}
	return level
}

// Seals reports whether a record at this level stores its number sealed, with the number's
// hash beside it. Only the exact level enhanced does; every other level stores the number
// as it is, under the level's own label, so both runtimes read the record the same way.
func Seals(level string) bool { return level == LevelEnhanced }

// FriendlyName is the friendly name stored on a new record: the provider's, except for an
// owner at the enhanced level, whose record stores none.
func FriendlyName(level string, provider *string) *string {
	if Seals(level) {
		return nil
	}
	return provider
}

// Row is what the rules need to know of one stored number.
type Row struct {
	// ID is the document id.
	ID string
	// Number is the phone_number field as stored: sealed or plain.
	Number string
	// Hash is the phone_number_hash field, empty when absent.
	Hash string
	// Primary is true only for a stored boolean true.
	Primary bool
}

// Find returns the id of the owner's record of a number: the first whose stored hash is the
// number's, else the first whose stored number is the number itself.
func Find(rows []Row, number, hash string) (string, bool) {
	for _, row := range rows {
		if row.Hash != "" && row.Hash == hash {
			return row.ID, true
		}
	}
	for _, row := range rows {
		if row.Number == number {
			return row.ID, true
		}
	}
	return "", false
}

// PrimaryIndex is the index of the owner's primary number: the first marked primary, else
// the first of all; -1 when the owner has none.
func PrimaryIndex(rows []Row) int {
	for i, row := range rows {
		if row.Primary {
			return i
		}
	}
	if len(rows) > 0 {
		return 0
	}
	return -1
}

// FirstIsPrimary reports whether a new record is the primary: only the owner's first.
func FirstIsPrimary(existing int) bool { return existing == 0 }
