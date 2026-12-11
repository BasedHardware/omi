package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"strings"
)

const rulePhoneSealedFields = "phone-sealed-fields"

func describePhoneSealedFields(one *caseFile, expected, observed *outcome) error {
	if one.Unit != "phone-calls" {
		return fmt.Errorf("%s requires the phone-calls fixture key", rulePhoneSealedFields)
	}
	claimant := ""
	for _, h := range one.When.Headers {
		if strings.EqualFold(h[0], "authorization") {
			if owner, ok := strings.CutPrefix(h[1], "Bearer apitest-admin-key-0123456789abcdef"); ok {
				claimant = owner
			}
		}
	}
	for _, side := range []*outcome{expected, observed} {
		for path, raw := range side.FirestoreAfter {
			document, documentOK := raw.(map[string]any)
			fields, fieldsOK := document["fields"].(map[string]any)
			if !documentOK || !fieldsOK {
				continue
			}
			parts := strings.Split(path, "/")
			switch {
			case len(parts) == 4 && parts[0] == "users" && parts[2] == "phone_numbers":
				level, ok := fields["data_protection_level"].(map[string]any)
				if !ok || level["stringValue"] != "enhanced" {
					continue
				}
				if err := digestPhoneField(fields, "phone_number", parts[1]); err != nil {
					return err
				}
			case len(parts) == 2 && parts[0] == "pending_verifications" && fields["result"] != nil:
				if err := digestPhoneField(fields, "result", claimant); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

func digestPhoneField(fields map[string]any, name, owner string) error {
	const fixtureKey = "test-encryption-secret-for-e2e-testing-32chars!"
	bad := fmt.Errorf("%s: %s is not a valid envelope for its fixture owner", rulePhoneSealedFields, name)
	field, fieldOK := fields[name].(map[string]any)
	value, valueOK := field["stringValue"].(string)
	if !fieldOK || !valueOK || owner == "" || value == "" {
		return bad
	}
	key, err := hkdf.Key(sha256.New, []byte(fixtureKey), []byte(owner), "user-data-encryption", 32)
	if err != nil {
		return bad
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return bad
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return bad
	}
	raw, err := base64.StdEncoding.Strict().DecodeString(value)
	if err != nil || len(raw) < gcm.NonceSize()+gcm.Overhead() {
		return bad
	}
	plain, err := gcm.Open(nil, raw[:gcm.NonceSize()], raw[gcm.NonceSize():], nil)
	if err != nil || len(plain) == 0 {
		return bad
	}
	field["stringValue"] = fmt.Sprintf("sha256:%x", sha256.Sum256(plain))
	return nil
}
