package safehttp_test

import (
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

func TestPublicDialRefusesPrivateLoopbackAndMixedAnswers(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		t.Error("a loopback endpoint must never be dialed")
	}))
	defer server.Close()
	dial := safehttp.PublicDial(&net.Resolver{}, &net.Dialer{})
	if _, err := dial(t.Context(), "tcp", server.Listener.Addr().String()); !errors.Is(err, safehttp.ErrUnsafeAddress) {
		t.Fatalf("loopback: %v", err)
	}
	if _, err := dial(t.Context(), "tcp", "no-port"); !errors.Is(err, safehttp.ErrUnsafeAddress) {
		t.Fatalf("malformed address: %v", err)
	}
	for _, answer := range [][]string{
		{}, {"8.8.8.8", "::ffff:127.0.0.1"}, {"10.0.0.1"}, {"169.254.169.254"}, {"100.64.0.1"},
		{"192.168.1.1"}, {"::1"}, {"fe80::1"}, {"fc00::1"}, {"2001:db8::1"}, {"2002:a00:1::1"}, {"0.0.0.0"},
		{"224.0.0.1"}, {"198.18.0.1"},
	} {
		ips := make([]netip.Addr, 0, len(answer))
		for _, s := range answer {
			ips = append(ips, netip.MustParseAddr(s))
		}
		if err := safehttp.ValidateAddresses(ips); !errors.Is(err, safehttp.ErrUnsafeAddress) {
			t.Errorf("%v accepted", answer)
		}
	}
	for _, public := range []string{"8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.4.4"} {
		if err := safehttp.ValidateAddresses([]netip.Addr{netip.MustParseAddr(public)}); err != nil {
			t.Errorf("%s refused: %v", public, err)
		}
	}
}

func TestAppendQueryParamsMatchesPythonAppendQueryParams(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		query  string
		params []safehttp.QueryParam
		want   string
	}{
		{"", []safehttp.QueryParam{{Name: "uid", Value: "u"}}, "uid=u"},
		{
			"z=one%20two&flag&&%75id=old&tag=%2f&z=%20&broken=%ZZ&encoding=%FF%FF%E2%82x",
			[]safehttp.QueryParam{{Name: "uid", Value: "owner"}},
			"z=one+two&flag=&tag=%2F&z=+&broken=%25ZZ&encoding=%EF%BF%BD%EF%BF%BD%EF%BF%BDx&uid=owner",
		},
		{
			"uid=x&a=1&sample_rate=9",
			[]safehttp.QueryParam{{Name: "sample_rate", Value: "16000"}, {Name: "uid", Value: "a+b&c"}},
			"a=1&sample_rate=16000&uid=a%2Bb%26c",
		},
	} {
		if got := safehttp.AppendQueryParams(tc.query, tc.params...); got != tc.want {
			t.Errorf("%q: got %q, want %q", tc.query, got, tc.want)
		}
	}
}
