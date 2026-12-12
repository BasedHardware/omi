package gcsstore

import (
	"context"
	"encoding/json"
	"errors"
	"net/url"

	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// NewWithIAM signs through IAM Credentials using the same OAuth source as
// storage. It requires no local service account private key.
func NewWithIAM(cfg Config, iam cloudhttp.Config) (*Store, error) {
	client, err := cloudhttp.New(iam)
	if err != nil {
		return nil, err
	}
	path := "/v1/projects/-/serviceAccounts/" + url.PathEscape(cfg.Email) + ":signBlob"
	token := cfg.Token
	cfg.SignBlob = func(ctx context.Context, payload []byte) ([]byte, error) {
		body, sendErr := client.JSON(ctx, cloudhttp.Request{Path: path, Token: token, Limit: 65536}, map[string][]byte{"payload": payload}, 65536)
		if sendErr != nil {
			return nil, sendErr
		}
		var reply struct {
			SignedBlob []byte `json:"signedBlob"`
		}
		if json.Unmarshal(body, &reply) != nil || len(reply.SignedBlob) == 0 {
			return nil, errors.New("gcs: invalid IAM signature")
		}
		return reply.SignedBlob, nil
	}
	return New(cfg)
}
