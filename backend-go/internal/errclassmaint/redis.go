package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	baselineKey = "errclass:baseline"
	alertPrefix = "errclass:alerted:"
	baselineTTL = 9 * 24 * 3600
	alertTTL    = 6 * 3600
	redisBatch  = 256
)

// RedisCommand runs an EVAL command and decodes a flat response of Redis strings.
// Wire it to a bounded, non-cluster Redis client.
type RedisCommand func(ctx context.Context, g queue.Guarded, args ...string) ([]string, error)

// RedisBaseline implements Python's hash and alert keys with atomic writes per batch.
type RedisBaseline struct{ command RedisCommand }

// NewRedisBaseline binds the compatible keyspace to a guarded Redis transport.
func NewRedisBaseline(command RedisCommand) (*RedisBaseline, error) {
	if command == nil {
		return nil, ErrInvalid
	}
	return &RedisBaseline{command: command}, nil
}

const loadScript = `
local result = {}
for i = 2, #KEYS do
  result[#result+1] = redis.call('HGET', KEYS[1], ARGV[i-1]) or ''
  result[#result+1] = tostring(redis.call('EXISTS', KEYS[i]))
end
return result
`

// Check the full batch before writing. A different writer or a TTL expiring between
// Load and Commit makes the attempt retry against the current Redis state.
const commitScript = `
for i = 2, #KEYS do
  local p = 4 + (i-2)*5
  if (redis.call('HGET', KEYS[1], ARGV[p]) or '') ~= ARGV[p+1]
    or tostring(redis.call('EXISTS', KEYS[i])) ~= ARGV[p+2] then
    return {'changed'}
  end
end
for i = 2, #KEYS do
  local p = 4 + (i-2)*5
  redis.call('HSET', KEYS[1], ARGV[p], ARGV[p+3])
  if ARGV[p+4] == '1' then
    redis.call('SET', KEYS[i], ARGV[3], 'EX', ARGV[2])
  end
end
redis.call('EXPIRE', KEYS[1], ARGV[1])
return {'ok'}
`

func evalArgs(script string, fields []string) []string {
	args := make([]string, 0, 3+len(fields))
	args = append(args, "EVAL", script, strconv.Itoa(len(fields)+1), baselineKey)
	for _, field := range fields {
		args = append(args, alertPrefix+field)
	}
	return args
}

var errBaseline = errors.New("errclassmaint: Redis baseline unavailable or changed")

// Keep the command cause inspectable without including remote text in Error.
type baselineError struct{ cause error }

func (e *baselineError) Error() string        { return errBaseline.Error() }
func (e *baselineError) Unwrap() error        { return e.cause }
func (e *baselineError) Is(target error) bool { return target == errBaseline }

func (r *RedisBaseline) run(ctx context.Context, g queue.Guarded, args []string, ops *int) ([]string, error) {
	if err := g.Err(); err != nil {
		return nil, err
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	*ops++
	values, err := r.command(ctx, g, args...)
	if err != nil {
		return nil, &baselineError{cause: err}
	}
	return values, nil
}

// Load takes a bounded snapshot of the observed classes from the Python keyspace.
func (r *RedisBaseline) Load(ctx context.Context, g queue.Guarded, fields []string) (Snapshot, int, error) {
	snapshot := Snapshot{
		fields:   fields,
		Baseline: rules.Baseline{Records: make(map[string]rules.Record), Alerted: make(map[string]bool)},
	}
	ops := 0
	for offset := 0; offset < len(fields); offset += redisBatch {
		batch := fields[offset:min(offset+redisBatch, len(fields))]
		args := append(evalArgs(loadScript, batch), batch...)
		values, err := r.run(ctx, g, args, &ops)
		if err != nil {
			return Snapshot{}, ops, err
		}
		if len(values) != 2*len(batch) {
			return Snapshot{}, ops, errBaseline
		}
		if err := decodeSnapshot(&snapshot, batch, values); err != nil {
			return Snapshot{}, ops, err
		}
	}
	return snapshot, ops, nil
}

func decodeSnapshot(s *Snapshot, fields, values []string) error {
	for i, field := range fields {
		raw, exists := values[2*i], values[2*i+1]
		if exists != "0" && exists != "1" {
			return errBaseline
		}
		if raw != "" {
			var record *rules.Record
			if err := json.Unmarshal([]byte(raw), &record); err != nil || record == nil {
				return errBaseline
			}
			s.Baseline.Records[field] = *record
		}
		s.Baseline.Alerted[field] = exists == "1"
	}
	s.version = append(s.version, values...)
	return nil
}

// Commit writes max-merged records and new markers without resetting existing dedupe TTLs.
func (r *RedisBaseline) Commit(ctx context.Context, g queue.Guarded, s Snapshot, result rules.Result, now int64) (int, error) {
	fired := make(map[string]bool, len(result.Fired))
	for _, alert := range result.Fired {
		fired[alert.Fingerprint] = true
	}
	ops := 0
	for offset := 0; offset < len(s.fields); offset += redisBatch {
		end := min(offset+redisBatch, len(s.fields))
		args, err := commitArgs(s.fields[offset:end], s.version[2*offset:2*end], result.Records, fired, now)
		if err != nil {
			return ops, err
		}
		values, err := r.run(ctx, g, args, &ops)
		if err != nil {
			return ops, err
		}
		if len(values) != 1 || values[0] != "ok" {
			return ops, errBaseline
		}
	}
	return ops, nil
}

func commitArgs(fields, version []string, records map[string]rules.Record, fired map[string]bool, now int64) ([]string, error) {
	args := append(evalArgs(commitScript, fields), strconv.Itoa(baselineTTL), strconv.Itoa(alertTTL), strconv.FormatInt(now, 10))
	for i, field := range fields {
		data, err := json.Marshal(records[field])
		if err != nil {
			return nil, errBaseline
		}
		marker := "0"
		if fired[field] {
			marker = "1"
		}
		args = append(args, field, version[2*i], version[2*i+1], string(data), marker)
	}
	return args, nil
}
