package apix

import (
	"context"
	"errors"
	"net/http"
	"time"
)

// Probe checks the loopback ops listener from inside a distroless container.
// Neither an ambient proxy nor a redirect may answer on behalf of the process.
func Probe(ctx context.Context, addr string, args []string) error {
	if len(args) != 1 || (args[0] != "/healthz" && args[0] != "/readyz") {
		return errors.New("invalid ops probe")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+args[0], nil)
	if err != nil {
		return err
	}
	client := http.Client{Timeout: 4 * time.Second, Transport: &http.Transport{DisableKeepAlives: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	if err := resp.Body.Close(); err != nil {
		return err
	}
	if resp.StatusCode != http.StatusOK {
		return errors.New("ops probe failed")
	}
	return nil
}
