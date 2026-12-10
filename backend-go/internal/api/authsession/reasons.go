package authsession

// The reasons this unit records. Each response has exactly one; none carries a request
// value. README.md maps Python's stage and failure_class pairs to them.
const (
	// ReasonOK: the route did what it was asked.
	ReasonOK Reason = "ok"
	// ReasonInvalidRequest: a required parameter is absent or a boolean does not parse (422).
	ReasonInvalidRequest Reason = "invalid_request"
	// ReasonStoreUnavailable: Redis did not answer; nothing was done after the failure.
	ReasonStoreUnavailable Reason = "store_unavailable"

	// ReasonProviderUnsupported: the provider is not google or apple.
	ReasonProviderUnsupported Reason = "provider_unsupported"
	// ReasonRedirectMissing: no redirect URI.
	ReasonRedirectMissing Reason = "redirect_missing"
	// ReasonRedirectMalformed: the redirect URI has no scheme or is not printable ASCII.
	ReasonRedirectMalformed Reason = "redirect_malformed"
	// ReasonRedirectNotLoopback: an http redirect URI that is not a loopback origin.
	ReasonRedirectNotLoopback Reason = "redirect_not_loopback"
	// ReasonRedirectScheme: a redirect scheme that may not receive a code.
	ReasonRedirectScheme Reason = "redirect_scheme_refused"
	// ReasonChallengeMissing: no PKCE challenge.
	ReasonChallengeMissing Reason = "pkce_challenge_missing"
	// ReasonChallengeMalformed: a PKCE challenge outside RFC 7636.
	ReasonChallengeMalformed Reason = "pkce_challenge_malformed"
	// ReasonChallengeMethod: a PKCE method other than S256.
	ReasonChallengeMethod Reason = "pkce_method_refused"
	// ReasonLegacyClientPage: a browser on a client without PKCE was shown the expired-link page.
	ReasonLegacyClientPage Reason = "legacy_client_page"
	// ReasonProviderNotConfigured: the deployment has no complete configuration for the provider.
	ReasonProviderNotConfigured Reason = "provider_not_configured"

	// ReasonConsentCancelled: the provider reported that the user refused consent.
	ReasonConsentCancelled Reason = "consent_cancelled"
	// ReasonProviderError: the provider reported an RFC 6749 error other than access_denied.
	ReasonProviderError Reason = "provider_error"
	// ReasonProviderErrorOther: the provider reported an error that is not an RFC 6749 code.
	ReasonProviderErrorOther Reason = "provider_error_other"
	// ReasonSessionUnknown: no live session for the state: expired, already taken or never made.
	ReasonSessionUnknown Reason = "session_unknown"
	// ReasonSessionCorrupt: the stored session does not pass the checks authorize applies.
	ReasonSessionCorrupt Reason = "session_corrupt"
	// ReasonSessionProvider: the session was started for the other provider.
	ReasonSessionProvider Reason = "session_provider_mismatch"
	// ReasonProviderCodeMissing: the callback carried no provider code.
	ReasonProviderCodeMissing Reason = "provider_code_missing"
	// ReasonProviderRefused: the provider's token endpoint refused the code.
	ReasonProviderRefused Reason = "provider_refused"
	// ReasonProviderIncomplete: the provider answered without the tokens a sign-in needs.
	ReasonProviderIncomplete Reason = "provider_incomplete"
	// ReasonProviderUnreachable: no usable answer from the provider's token endpoint.
	ReasonProviderUnreachable Reason = "provider_unreachable"

	// ReasonGrantUnsupported: a grant type other than authorization_code.
	ReasonGrantUnsupported Reason = "grant_unsupported"
	// ReasonCodeUnknown: no live grant for the code: expired, already redeemed or never issued.
	ReasonCodeUnknown Reason = "code_unknown"
	// ReasonCodeCorrupt: the stored grant does not pass the checks the callback applies.
	ReasonCodeCorrupt Reason = "code_corrupt"
	// ReasonRedirectMismatch: the redirect URI is not the one the code was issued for.
	ReasonRedirectMismatch Reason = "redirect_mismatch"
	// ReasonVerifierMissing: no PKCE verifier.
	ReasonVerifierMissing Reason = "pkce_verifier_missing"
	// ReasonVerifierMalformed: a PKCE verifier outside RFC 7636.
	ReasonVerifierMalformed Reason = "pkce_verifier_malformed"
	// ReasonVerifierMismatch: the verifier does not hash to the challenge.
	ReasonVerifierMismatch Reason = "pkce_verifier_mismatch"
	// ReasonIdentityRefused: Firebase refused the provider credential.
	ReasonIdentityRefused Reason = "identity_refused"
	// ReasonIdentityIncomplete: Firebase answered without a completed sign-in.
	ReasonIdentityIncomplete Reason = "identity_incomplete"
	// ReasonIdentityUnreachable: no usable answer from Firebase.
	ReasonIdentityUnreachable Reason = "identity_unreachable"
	// ReasonIdentityNotConfigured: the deployment has no Firebase API key.
	ReasonIdentityNotConfigured Reason = "identity_not_configured"
	// ReasonMintFailed: the custom token could not be signed.
	ReasonMintFailed Reason = "mint_failed"
	// ReasonMintUnavailable: the deployment has no signer.
	ReasonMintUnavailable Reason = "mint_unavailable"

	// ReasonLocalDevDisabled: the local-development route outside a local harness (404).
	ReasonLocalDevDisabled Reason = "local_dev_disabled"
	// ReasonLocalDevUID: the local-development route was given an empty uid.
	ReasonLocalDevUID Reason = "local_dev_uid_empty"
	// ReasonLocalDevUser: the emulator user could not be created.
	ReasonLocalDevUser Reason = "local_dev_user_failed"
	// ReasonLocalDevMint: the emulator token could not be made.
	ReasonLocalDevMint Reason = "local_dev_mint_failed"
)

// Reasons lists every reason this unit can record, each exactly once.
func Reasons() []Reason {
	return []Reason{
		ReasonOK, ReasonInvalidRequest, ReasonStoreUnavailable,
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
