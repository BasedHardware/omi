package twilio

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

// jwtHeader is the access JWT's header as PyJWT writes it for the Twilio SDK: keys
// sorted, no spaces.
const jwtHeader = `{"alg":"HS256","cty":"twilio-fpa;v=1","typ":"JWT"}`

// AccessToken mints the token the client SDK presents to Twilio to place calls through the
// TwiML application as identity: an HS256 JWT with a voice grant for outgoing calls only,
// valid from now for rules.TokenTTL. For one clock reading it is byte for byte the token
// the Twilio SDK mints.
func (c *Client) AccessToken(identity string, now time.Time) (string, error) {
	issued := now.Unix()
	var payload strings.Builder
	payload.WriteString(`{"jti":` + jsonString(c.cfg.APIKeySID+"-"+strconv.FormatInt(issued, 10)))
	payload.WriteString(`,"grants":{"voice":{"outgoing":{"application_sid":` + jsonString(c.cfg.TwiMLAppSID) + `}}`)
	if identity != "" {
		payload.WriteString(`,"identity":` + jsonString(identity))
	}
	payload.WriteString(`},"iss":` + jsonString(c.cfg.APIKeySID))
	payload.WriteString(`,"exp":` + strconv.FormatInt(issued+int64(rules.TokenTTL.Seconds()), 10))
	payload.WriteString(`,"nbf":` + strconv.FormatInt(issued, 10))
	payload.WriteString(`,"sub":` + jsonString(c.cfg.AccountSID) + `}`)
	encoding := base64.RawURLEncoding
	signing := encoding.EncodeToString([]byte(jwtHeader)) + "." + encoding.EncodeToString([]byte(payload.String()))
	mac := hmac.New(sha256.New, []byte(c.cfg.APIKeySecret))
	if _, err := mac.Write([]byte(signing)); err != nil {
		return "", err
	}
	return signing + "." + encoding.EncodeToString(mac.Sum(nil)), nil
}

// jsonString writes s as Python's json.dumps does: every character outside ASCII escaped.
func jsonString(s string) string {
	const hexDigits = "0123456789abcdef"
	var b strings.Builder
	b.WriteByte('"')
	// escape writes one UTF-16 code unit, which is below 0x10000 by construction.
	escape := func(unit rune) {
		b.WriteString(`\u`)
		for shift := 12; shift >= 0; shift -= 4 {
			b.WriteByte(hexDigits[unit>>shift&0xf])
		}
	}
	for _, r := range s {
		switch {
		case r == '"' || r == '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r < 0x20:
			escape(r)
		case r < 0x80:
			b.WriteRune(r)
		case r > 0xffff:
			high, low := utf16.EncodeRune(r)
			escape(high)
			escape(low)
		default:
			escape(r)
		}
	}
	b.WriteByte('"')
	return b.String()
}
