package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
)

var errPodProof = errors.New("incomplete producer pod proof")

// A consistent, unfiltered namespace LIST includes terminating and unready
// producers. Reject pagination rather than treating a missing page as absence.
func producerPods(ctx context.Context) (pushdrecord.PodProof, error) {
	const mount = "/var/run/secrets/kubernetes.io/serviceaccount/"
	ns, e := os.ReadFile(mount + "namespace")
	if e != nil || len(ns) == 0 {
		return pushdrecord.PodProof{}, errPodProof
	}
	token, e := os.ReadFile(mount + "token")
	if e != nil || len(token) == 0 {
		return pushdrecord.PodProof{}, errPodProof
	}
	pem, e := os.ReadFile(mount + "ca.crt")
	roots := x509.NewCertPool()
	if e != nil || !roots.AppendCertsFromPEM(pem) {
		return pushdrecord.PodProof{}, errPodProof
	}
	client := http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	defer client.CloseIdleConnections()
	namespace := strings.TrimSpace(string(ns))
	req, e := http.NewRequestWithContext(ctx, http.MethodGet, "https://kubernetes.default.svc/api/v1/namespaces/"+url.PathEscape(namespace)+"/pods", nil)
	if e != nil {
		return pushdrecord.PodProof{}, errPodProof
	}
	req.Header.Set("Authorization", "Bearer "+strings.TrimSpace(string(token)))
	start := time.Now()
	resp, e := client.Do(req)
	if e != nil {
		return pushdrecord.PodProof{}, errPodProof
	}
	proof, err := decodePods(resp, namespace, start)
	if closeErr := resp.Body.Close(); closeErr != nil {
		return pushdrecord.PodProof{}, errPodProof
	}
	return proof, err
}

func decodePods(resp *http.Response, namespace string, start time.Time) (pushdrecord.PodProof, error) {
	var list struct {
		Kind       string `json:"kind"`
		APIVersion string `json:"apiVersion"`
		Metadata   struct {
			ResourceVersion    string `json:"resourceVersion"`
			Continue           string `json:"continue"`
			RemainingItemCount int    `json:"remainingItemCount"`
		} `json:"metadata"`
		Items []struct {
			Metadata struct {
				Name      string `json:"name"`
				Namespace string `json:"namespace"`
			} `json:"metadata"`
		} `json:"items"`
	}
	var zero pushdrecord.PodProof
	const limit = 32 << 20
	b, e := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if resp.StatusCode != http.StatusOK || e != nil || len(b) > limit || json.Unmarshal(b, &list) != nil || list.Kind != "PodList" || list.APIVersion != "v1" || list.Metadata.ResourceVersion == "" || list.Metadata.ResourceVersion == "0" || list.Metadata.Continue != "" || list.Metadata.RemainingItemCount != 0 || len(list.Items) == 0 {
		return zero, errPodProof
	}
	p := pushdrecord.PodProof{At: start, Present: map[string]bool{}}
	for _, item := range list.Items {
		m := item.Metadata
		if m.Name == "" || m.Namespace != namespace || p.Present[m.Name] {
			return zero, errPodProof
		}
		p.Present[m.Name] = true
	}
	if !p.Fresh(time.Now()) {
		return zero, errPodProof
	}
	return p, nil
}
