package users

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Geolocation is the bounded location cached for the current owner.
type Geolocation struct {
	Latitude      *float64   `json:"latitude"`
	Longitude     *float64   `json:"longitude"`
	GooglePlaceID *string    `json:"google_place_id,omitempty"`
	Address       *string    `json:"address,omitempty"`
	LocationType  *string    `json:"location_type,omitempty"`
	CapturedAt    *time.Time `json:"captured_at,omitempty"`
	CaptureSource *string    `json:"capture_source,omitempty"`
	Accuracy      *float64   `json:"accuracy,omitempty"`
	Altitude      *float64   `json:"altitude,omitempty"`
}

func decodeGeolocation(in apix.Input) (Geolocation, *apix.Error) {
	var value Geolocation
	if err := decodeBody(in, &value); err != nil {
		return value, err
	}
	if value.Latitude == nil {
		return value, invalid("body", "latitude", "missing", nil)
	}
	if value.Longitude == nil {
		return value, invalid("body", "longitude", "missing", nil)
	}
	if value.CaptureSource != nil {
		switch *value.CaptureSource {
		case "current_position", "last_known_position", "manual", "integration":
		default:
			return value, invalid("body", "capture_source", "literal_error", *value.CaptureSource)
		}
	}
	if value.Accuracy != nil && *value.Accuracy < 0 {
		return value, invalid("body", "accuracy", "greater_than_equal", *value.Accuracy)
	}
	return value, nil
}

func (p Ports) setGeolocation(ctx context.Context, call apix.Call, value Geolocation) (answer, error) {
	result := answer{"status": "ok", "message": nil}
	if *value.Latitude < -90 || *value.Latitude > 90 || *value.Longitude < -180 || *value.Longitude > 180 {
		result["message"] = "Location ignored because its coordinates are invalid."
		return result, nil
	}
	unchanged, err := p.Store.CacheGeolocation(ctx, call, value)
	if unchanged {
		result["message"] = "Location not changed significantly."
	}
	return result, err
}
