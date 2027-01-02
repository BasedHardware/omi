// Package safehttp sends requests to user-configured webhook URLs without letting them
// reach a private address (SSRF), and builds their query strings the way Python's webhook
// code does.
//
// PublicDial resolves the host, refuses the connection unless every resolved address is
// public, and dials only those validated addresses. TLS still verifies the URL's host name,
// because the dial replaces only the TCP connection.
package safehttp

import (
	"context"
	"errors"
	"net"
	"net/netip"
)

// ErrUnsafeAddress means the destination resolved to no address, or to at least one address
// that is not public.
var ErrUnsafeAddress = errors.New("safehttp: destination address is not public")

// PublicDial returns a DialContext that connects only to public addresses.
func PublicDial(resolver *net.Resolver, dialer *net.Dialer) func(context.Context, string, string) (net.Conn, error) {
	return func(ctx context.Context, network, address string) (net.Conn, error) {
		host, port, err := net.SplitHostPort(address)
		if err != nil {
			return nil, ErrUnsafeAddress
		}
		ips, err := resolver.LookupNetIP(ctx, "ip", host)
		if err != nil {
			return nil, err
		}
		return DialPublic(ctx, dialer, network, port, ips)
	}
}

// DialPublic dials previously resolved addresses after validating the entire answer.
// It never performs another host lookup.
func DialPublic(ctx context.Context, dialer *net.Dialer, network, port string, ips []netip.Addr) (net.Conn, error) {
	if err := ValidateAddresses(ips); err != nil {
		return nil, err
	}
	var dialErr error
	for _, ip := range ips {
		conn, err := dialer.DialContext(ctx, network, net.JoinHostPort(ip.String(), port))
		if err == nil {
			return conn, nil
		}
		dialErr = err
	}
	return nil, dialErr
}

// ValidateAddresses refuses an empty answer and any answer with a non-public address, so a
// host that resolves to both a public and a private address is refused.
func ValidateAddresses(ips []netip.Addr) error {
	if len(ips) == 0 {
		return ErrUnsafeAddress
	}
	for _, ip := range ips {
		if !publicAddress(ip.Unmap()) {
			return ErrUnsafeAddress
		}
	}
	return nil
}

func publicAddress(ip netip.Addr) bool {
	if !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.Zone() != "" {
		return false
	}
	if ip.Is6() && !netip.MustParsePrefix("2000::/3").Contains(ip) {
		return false
	}
	for _, block := range [...]string{
		"0.0.0.0/8", "100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24",
		"192.88.99.0/24", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4",
		"2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20",
	} {
		if netip.MustParsePrefix(block).Contains(ip) {
			return false
		}
	}
	return true
}
