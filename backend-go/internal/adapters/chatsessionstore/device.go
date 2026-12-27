package chatsessionstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// WithDeviceResults points the returning client at the same Redis as the waiting worker.
func (s *Store) WithDeviceResults(redis *redisx.Client) *Store {
	s.results = redis
	return s
}

const deliverScript = `if redis.call('EXISTS',KEYS[1]) == 0 then return 0 end
redis.call('SETEX',KEYS[2],600,ARGV[1])
redis.call('DEL',KEYS[1])
return 1`

// Deliver consumes the in-flight marker only after SETEX succeeds.
func (s *Store) Deliver(ctx context.Context, call apix.Call, req chatsessions.DeviceResult) (chatsessions.Status, error) {
	value, ok := parsePyJSON(req.Payload)
	if !ok {
		return chatsessions.Status{}, apix.BadJSON(0)
	}
	payload := dumpPyJSON(value)
	if len(payload) > 64*1024 {
		return chatsessions.Status{}, &apix.Error{Status: 413, Reason: apix.ReasonInvalidRequest, Detail: "Device tool result too large"}
	}
	suffix := call.Tenant() + ":" + req.ID
	result, err := s.results.Do(ctx, "EVAL", deliverScript, "2", "device_tool_inflight:"+suffix, "device_tool_result:"+suffix, payload)
	if err != nil {
		return chatsessions.Status{}, err
	}
	if result.Int == 0 {
		return chatsessions.Status{}, &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "No such in-flight device tool call"}
	}
	return chatsessions.Status{Status: "accepted"}, nil
}
