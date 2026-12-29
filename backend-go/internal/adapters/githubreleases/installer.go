package githubreleases

import (
	"context"
	"net"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// A progressing installer can take many read intervals. Bound the whole
// transfer separately and refresh the socket deadline on each read.
const installerTimeout = 10 * time.Minute

func candidateTransport(idle time.Duration) *http.Transport {
	dialer := &net.Dialer{Timeout: 5 * time.Second}
	return &http.Transport{
		DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
			conn, err := dialer.DialContext(ctx, network, address)
			if err != nil {
				return nil, err
			}
			return assetConn{conn, idle}, nil
		},
		TLSHandshakeTimeout:   5 * time.Second,
		ResponseHeaderTimeout: idle,
		IdleConnTimeout:       5 * time.Second,
		MaxIdleConnsPerHost:   4,
	}
}

type assetConn struct {
	net.Conn
	idle time.Duration
}

func (c assetConn) Read(buf []byte) (int, error) {
	if err := c.SetReadDeadline(clock.System{}.Now().Add(c.idle)); err != nil {
		return 0, err
	}
	return c.Conn.Read(buf)
}
