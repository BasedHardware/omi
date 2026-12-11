package twilio

import (
	"crypto/hmac"
	"crypto/sha1"
	"encoding/base64"
	"errors"
	"net/url"
	"sort"
	"strings"
)

// signedURLs returns the two forms of the webhook URL a Twilio signature may cover, as the
// Twilio SDK's validator computes them: without a port, and with one (the scheme's default
// when the URL names none). Twilio is not consistent about which it signs.
func signedURLs(webhook string) ([2]string, error) {
	u, err := url.Parse(webhook)
	if err != nil || u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") || u.User != nil ||
		u.RawQuery != "" || u.Fragment != "" {
		return [2]string{}, errors.New("twilio: WebhookURL must be an http(s) URL without credentials, query or fragment")
	}
	without, with := *u, *u
	without.Host = u.Hostname()
	if u.Port() == "" {
		port := "80"
		if u.Scheme == "https" {
			port = "443"
		}
		with.Host = u.Hostname() + ":" + port
	}
	return [2]string{without.String(), with.String()}, nil
}

// sign is Twilio's request signature: HMAC-SHA1, keyed by the auth token, over the URL
// followed by every form field's name and value, fields sorted by name. The algorithm is
// Twilio's, not a choice made here.
func sign(token, signedURL string, fields map[string]string) string {
	names := make([]string, 0, len(fields))
	for name := range fields {
		names = append(names, name)
	}
	sort.Strings(names)
	var message strings.Builder
	message.WriteString(signedURL)
	for _, name := range names {
		message.WriteString(name)
		message.WriteString(fields[name])
	}
	mac := hmac.New(sha1.New, []byte(token))
	mac.Write([]byte(message.String()))
	return base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

// ValidSignature reports whether signature is Twilio's for a request to the webhook URL
// carrying these form fields. The comparison takes the same time whatever the signature.
func (c *Client) ValidSignature(fields map[string]string, signature string) bool {
	valid := false
	for _, signedURL := range c.signed {
		if hmac.Equal([]byte(sign(c.cfg.AuthToken, signedURL, fields)), []byte(signature)) {
			valid = true
		}
	}
	return valid
}
