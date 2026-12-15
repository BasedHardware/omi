package synchttp

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AudioName is the three owner-facing playback routes. No task or upload authority.
const AudioName = "synchttp-audio"

// Player works only on the authenticated owner's conversation snapshot.
type Player interface {
	Play(context.Context, apix.Call, PlaybackRequest) (Playback, error)
}

// AudioReader limits the playback adapter to deletion-fenced reads.
type AudioReader interface {
	Load(context.Context, apix.Call, string, string, any) (bool, error)
}

type audioHandler struct {
	Store AudioReader
	Aux   Player
}

// AudioUnit binds only the playback subset, including the static /urls route.
func AudioUnit(store AudioReader, player Player) (apix.Unit, error) {
	if store == nil || player == nil {
		return apix.Unit{}, errors.New("incomplete audio configuration")
	}
	u := AudioDeclaration()
	h := audioHandler{store, player}
	for i, route := range u.Routes {
		u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
				return h.play(ctx, c, in, route.Pattern), nil
			}, func(o output) output { return o })
	}
	return u, nil
}

// AudioDeclaration describes the routes without creating clients or reading settings.
func AudioDeclaration() apix.Unit {
	u := apix.Unit{Name: AudioName, Reasons: []apix.Reason{"sync_response"}}
	for _, item := range []struct{ method, suffix string }{{"POST", "precache"}, {"GET", "urls"}, {"GET", "{audio_file_id}"}} {
		path := audio + item.suffix
		policy := routePolicy(item.method, path)
		policy.AuthActivity = apix.AuthWithActivityHooks
		u.Routes = append(u.Routes, apix.Route{Method: item.method, Pattern: path, Policy: policy})
	}
	return u
}

// AudioConversation is the projection rechecked before publishing or disclosing audio.
type AudioConversation struct {
	Deleted      bool             `firestore:"deleted" json:"deleted"`
	Locked       bool             `firestore:"is_locked" json:"is_locked"`
	Files        []map[string]any `firestore:"audio_files" json:"audio_files"`
	Epoch        any              `firestore:"playback_eager_epoch" json:"playback_eager_epoch"`
	Pieces       []map[string]any `firestore:"recording_pieces" json:"recording_pieces"`
	Owner        string           `firestore:"record_lane_owner" json:"record_lane_owner"`
	Started      any              `firestore:"started_at" json:"started_at"`
	Created      any              `firestore:"created_at" json:"created_at"`
	Stamp        map[string]any   `firestore:"conversation_audio" json:"conversation_audio"`
	Artifact     string           `firestore:"conversation_audio_artifact_fingerprint" json:"conversation_audio_artifact_fingerprint"`
	DeletedSpans []map[string]any `firestore:"deleted_spans" json:"deleted_spans"`
}
