package speakers

import (
	"context"
	"errors"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrSampleMissing denotes an index outside the current ordered sample list.
var ErrSampleMissing = errors.New("sample missing")

type sampleRequest struct {
	person string
	index  int
	names  []string
}

var integerPath = regexp.MustCompile(`^[+-]?[0-9](_?[0-9])*(\.0+)?$`)

func decodeSample(in apix.Input) (sampleRequest, *apix.Error) {
	raw := in.Path("sample_index")
	value := strings.TrimSpace(raw)
	if !integerPath.MatchString(value) {
		return sampleRequest{}, apix.Invalid(issue("int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw, "path", "sample_index"))
	}
	whole, _, _ := strings.Cut(value, ".")
	index, err := strconv.Atoi(strings.ReplaceAll(whole, "_", ""))
	if err != nil {
		index = -1
	}
	return sampleRequest{in.Path("person_id"), index, in.Query("sample_id")}, nil
}

func deleteSample(s MountedMetadata, p Profiles) apix.HandlerFunc {
	return apix.Typed(decodeSample, underGate(s, func(ctx context.Context, c apix.Call, r sampleRequest) (map[string]any, error) {
		path, err := s.SampleAt(ctx, c, r.person, r.index)
		switch {
		case errors.Is(err, ErrPersonMissing):
			return nil, &apix.Error{Status: 404, Reason: "person_missing", Detail: "Person not found"}
		case errors.Is(err, ErrSampleMissing):
			return nil, &apix.Error{Status: 404, Reason: "sample_missing", Detail: "Sample not found"}
		case err != nil:
			return nil, internalError("invalid_state")
		}
		name := path[strings.LastIndexByte(path, '/')+1:]
		if len(r.names) > 0 && r.names[len(r.names)-1] != name {
			return nil, &apix.Error{Status: 409, Reason: "sample_changed", Detail: "Sample list changed"}
		}
		if err = p.DeleteSample(ctx, c, r.person, path, s.MayDelete); err != nil {
			return nil, deleteError(err, "profile_unavailable")
		}
		if err = s.RemoveSample(ctx, c, r.person, path); err != nil {
			return nil, deleteError(err, "invalid_state")
		}
		return map[string]any{"status": "ok", "message": nil}, nil
	}), jsonOutput[map[string]any])
}

type extraRequest struct{ person, memory, file string }

func decodeExtra(in apix.Input) (extraRequest, *apix.Error) {
	memory, issues := apix.QueryString(in, "memory_id")
	raw, missing := apix.QueryString(in, "segment_idx")
	issues = append(issues, missing...)
	value := strings.TrimSpace(raw)
	if len(missing) == 0 && !integerPath.MatchString(value) {
		issues = append(issues, issue("int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw, "query", "segment_idx"))
	}
	if len(issues) > 0 {
		return extraRequest{}, apix.Invalid(issues...)
	}
	person, _ := apix.QueryString(in, "person_id")
	if person == "null" {
		person = ""
	}
	if memory == "" || memory == "." || memory == ".." || strings.ContainsAny(memory, "/\\") {
		return extraRequest{}, &apix.Error{Status: 422, Reason: "invalid_memory_id", Detail: "Invalid memory_id"}
	}
	if person == "." || person == ".." || strings.ContainsAny(person, "/\\") {
		return extraRequest{}, &apix.Error{Status: 422, Reason: "invalid_person_id", Detail: "Invalid person_id"}
	}
	whole, _, _ := strings.Cut(value, ".")
	digits := strings.TrimLeft(strings.ReplaceAll(whole, "_", ""), "+-0")
	if digits == "" {
		digits = "0"
	} else if strings.HasPrefix(whole, "-") {
		digits = "-" + digits
	}
	return extraRequest{person, memory, memory + "_segment_" + digits + ".wav"}, nil
}

func deleteExtra(s MountedMetadata, p Profiles) apix.HandlerFunc {
	return apix.Typed(decodeExtra, underGate(s, func(ctx context.Context, c apix.Call, r extraRequest) (map[string]string, error) {
		if r.person == "" {
			if err := p.DeleteAdditional(ctx, c, r.file, s.MayDelete); err != nil {
				return nil, deleteError(err, "profile_unavailable")
			}
		} else {
			// A failed direct delete must not skip the remaining samples or
			// let the metadata commit. Missing objects are safe to retry.
			storageErr := p.DeleteSample(ctx, c, r.person, r.file, s.MayDelete)
			err := s.RetractProfile(ctx, c, r.person, r.memory, func(call apix.Call, paths []string) error {
				storageErr = errors.Join(storageErr, p.DeletePaths(ctx, call, r.person, paths, s.MayDelete))
				return storageErr
			})
			if storageErr != nil {
				return nil, deleteError(storageErr, "profile_unavailable")
			}
			if err != nil {
				return nil, deleteError(err, "invalid_state")
			}
		}
		return map[string]string{"status": "ok"}, nil
	}), jsonOutput[map[string]string])
}

// ErrAccountBusy marks an active or unavailable destructive gate.
var ErrAccountBusy = errors.New("account gate busy")

func deleteError(err error, reason apix.Reason) error {
	if errors.Is(err, ErrAccountBusy) {
		return &apix.Error{Status: 409, Reason: "account_gate_busy", Detail: "account_gate_busy", Header: map[string]string{"Retry-After": "2"}}
	}
	return internalError(reason)
}

// underGate holds the account from before the first lookup until the last write.
func underGate[I, O any](s personRemover, remove func(context.Context, apix.Call, I) (O, error)) func(context.Context, apix.Call, I) (O, error) {
	return func(ctx context.Context, c apix.Call, in I) (O, error) {
		work, release, err := s.HoldAccount(ctx, c)
		if err != nil {
			var none O
			return none, deleteError(err, "invalid_state")
		}
		defer release()
		return remove(work, c, in)
	}
}

func deletePerson(s MountedMetadata, p Profiles) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (string, *apix.Error) { return in.Path("person_id"), nil }, underGate(s, func(ctx context.Context, c apix.Call, id string) (struct{}, error) {
		err := s.DeletePerson(ctx, c, id, func(call apix.Call) error {
			return p.DeleteDirectory(ctx, call, id, s.MayDelete)
		})
		if err != nil {
			return struct{}{}, deleteError(err, "invalid_state")
		}
		return struct{}{}, nil
	}), func(struct{}) apix.Output {
		return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}
	})
}
