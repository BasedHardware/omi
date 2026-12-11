// Package users declares the bounded request metric outcomes.
package users

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

const (
	reasonPreferenceClear apix.Reason = "preference_clear_failed"
	reasonProfileMissing  apix.Reason = "profile_missing"
	reasonLanguage        apix.Reason = "language_unsupported"
	reasonVocabulary      apix.Reason = "vocabulary_too_long"
	reasonDisclosure      apix.Reason = "disclosure_required"
)

// Reasons lists all custom outcomes emitted by the users routes.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonProfileMissing, reasonLanguage, reasonVocabulary, reasonDisclosure, reasonPreferenceClear}
}
