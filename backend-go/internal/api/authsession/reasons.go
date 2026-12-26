package authsession

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// The reasons this unit records, besides the shell's own (apix.ReasonOK for a served request,
// apix.ReasonInvalidRequest for a 422). Each response has exactly one; none carries a request
// value. README.md maps Python's stage and failure_class pairs to them.
const (
	// ReasonStoreUnavailable: Redis did not answer; nothing was done after the failure.
	ReasonStoreUnavailable apix.Reason = "store_unavailable"

	// ReasonProviderUnsupported: the provider is not google or apple.
	ReasonProviderUnsupported apix.Reason = "provider_unsupported"
	// ReasonRedirectMissing: no redirect URI.
	ReasonRedirectMissing apix.Reason = "redirect_missing"
	// ReasonRedirectMalformed: the redirect URI has no scheme or is not printable ASCII.
	ReasonRedirectMalformed apix.Reason = "redirect_malformed"
	// ReasonRedirectNotLoopback: an http redirect URI that is not a loopback origin.
	ReasonRedirectNotLoopback apix.Reason = "redirect_not_loopback"
	// ReasonRedirectScheme: a redirect scheme that may not receive a code.
	ReasonRedirectScheme apix.Reason = "redirect_scheme_refused"
	// ReasonChallengeMissing: no PKCE challenge.
	ReasonChallengeMissing apix.Reason = "pkce_challenge_missing"
	// ReasonChallengeMalformed: a PKCE challenge outside RFC 7636.
	ReasonChallengeMalformed apix.Reason = "pkce_challenge_malformed"
	// ReasonChallengeMethod: a PKCE method other than S256.
	ReasonChallengeMethod apix.Reason = "pkce_method_refused"
	// ReasonLegacyClientPage: a browser on a client without PKCE was shown the expired-link page.
	ReasonLegacyClientPage apix.Reason = "legacy_client_page"
	// ReasonProviderNotConfigured: the deployment has no complete configuration for the provider.
	ReasonProviderNotConfigured apix.Reason = "provider_not_configured"

	// ReasonConsentCancelled: the provider reported that the user refused consent.
	ReasonConsentCancelled apix.Reason = "consent_cancelled"
	// ReasonProviderError: the provider reported an RFC 6749 error other than access_denied.
	ReasonProviderError apix.Reason = "provider_error"
	// ReasonProviderErrorOther: the provider reported an error that is not an RFC 6749 code.
	ReasonProviderErrorOther apix.Reason = "provider_error_other"
	// ReasonSessionUnknown: no live session for the state: expired, already taken or never made.
	ReasonSessionUnknown apix.Reason = "session_unknown"
	// ReasonSessionCorrupt: the stored session does not pass the checks authorize applies.
	ReasonSessionCorrupt apix.Reason = "session_corrupt"
	// ReasonSessionProvider: the session was started for the other provider.
	ReasonSessionProvider apix.Reason = "session_provider_mismatch"
	// ReasonProviderCodeMissing: the callback carried no provider code.
	ReasonProviderCodeMissing apix.Reason = "provider_code_missing"
	// ReasonProviderRefused: the provider's token endpoint refused the code.
	ReasonProviderRefused apix.Reason = "provider_refused"
	// ReasonProviderIncomplete: the provider answered without the tokens a sign-in needs.
	ReasonProviderIncomplete apix.Reason = "provider_incomplete"
	// ReasonProviderUnreachable: no usable answer from the provider's token endpoint.
	ReasonProviderUnreachable apix.Reason = "provider_unreachable"

	// ReasonGrantUnsupported: a grant type other than authorization_code.
	ReasonGrantUnsupported apix.Reason = "grant_unsupported"
	// ReasonCodeUnknown: no live grant for the code: expired, already redeemed or never issued.
	ReasonCodeUnknown apix.Reason = "code_unknown"
	// ReasonCodeCorrupt: the stored grant does not pass the checks the callback applies.
	ReasonCodeCorrupt apix.Reason = "code_corrupt"
	// ReasonRedirectMismatch: the redirect URI is not the one the code was issued for.
	ReasonRedirectMismatch apix.Reason = "redirect_mismatch"
	// ReasonVerifierMissing: no PKCE verifier.
	ReasonVerifierMissing apix.Reason = "pkce_verifier_missing"
	// ReasonVerifierMalformed: a PKCE verifier outside RFC 7636.
	ReasonVerifierMalformed apix.Reason = "pkce_verifier_malformed"
	// ReasonVerifierMismatch: the verifier does not hash to the challenge.
	ReasonVerifierMismatch apix.Reason = "pkce_verifier_mismatch"
	// ReasonIdentityRefused: Firebase refused the provider credential.
	ReasonIdentityRefused apix.Reason = "identity_refused"
	// ReasonIdentityIncomplete: Firebase answered without a completed sign-in.
	ReasonIdentityIncomplete apix.Reason = "identity_incomplete"
	// ReasonIdentityUnreachable: no usable answer from Firebase.
	ReasonIdentityUnreachable apix.Reason = "identity_unreachable"
	// ReasonIdentityNotConfigured: the deployment has no Firebase API key.
	ReasonIdentityNotConfigured apix.Reason = "identity_not_configured"
	// ReasonMintFailed: the custom token could not be signed.
	ReasonMintFailed apix.Reason = "mint_failed"
	// ReasonMintUnavailable: the deployment has no signer.
	ReasonMintUnavailable apix.Reason = "mint_unavailable"

	// ReasonLocalDevDisabled: the local-development route outside a local harness (404).
	ReasonLocalDevDisabled apix.Reason = "local_dev_disabled"
	// ReasonLocalDevUID: the local-development route was given an empty uid.
	ReasonLocalDevUID apix.Reason = "local_dev_uid_empty"
	// ReasonLocalDevUser: the emulator user could not be created.
	ReasonLocalDevUser apix.Reason = "local_dev_user_failed"
	// ReasonLocalDevMint: the emulator token could not be made.
	ReasonLocalDevMint apix.Reason = "local_dev_mint_failed"
)

// Reasons lists every reason this unit can record, each exactly once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonStoreUnavailable,
		ReasonProviderUnsupported, ReasonRedirectMissing, ReasonRedirectMalformed, ReasonRedirectNotLoopback,
		ReasonRedirectScheme, ReasonChallengeMissing, ReasonChallengeMalformed, ReasonChallengeMethod,
		ReasonLegacyClientPage, ReasonProviderNotConfigured,
		ReasonConsentCancelled, ReasonProviderError, ReasonProviderErrorOther, ReasonSessionUnknown,
		ReasonSessionCorrupt, ReasonSessionProvider, ReasonProviderCodeMissing, ReasonProviderRefused,
		ReasonProviderIncomplete, ReasonProviderUnreachable,
		ReasonGrantUnsupported, ReasonCodeUnknown, ReasonCodeCorrupt, ReasonRedirectMismatch,
		ReasonVerifierMissing, ReasonVerifierMalformed, ReasonVerifierMismatch, ReasonIdentityRefused,
		ReasonIdentityIncomplete, ReasonIdentityUnreachable, ReasonIdentityNotConfigured, ReasonMintFailed,
		ReasonMintUnavailable,
		ReasonLocalDevDisabled, ReasonLocalDevUID, ReasonLocalDevUser, ReasonLocalDevMint,
	}
}
