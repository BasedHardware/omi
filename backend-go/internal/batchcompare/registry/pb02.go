package registry

func pb02() Rule {
	return proposed("PB-02", "privacy-cache-window", PythonBug, []Cap{OmitInternal},
		[]string{"B23"}, []string{"backend/database/batch_privacy_write_cache.py:19", "backend/database/batch_privacy_attempt.py:21"},
		"Go reads privacy authority in the writing transaction and declines work after revocation.",
		[]Match{{Boundary: "privacy_refusal", Side: GoOnly, Reason: "privacy_cache"}},
		revocationRefused, ReplayOnly, "pb02-privacy-revocation-during-cache-window")
}
