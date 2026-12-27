package edge

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	// renderPollEvery and renderPolls are how a request waits for another request's render:
	// 60 looks at the cache, 250 ms apart, 15 s in all (utils/static_map.py:51-53).
	renderPollEvery = 250 * time.Millisecond
	renderPolls     = 60
)

type mapRequest struct {
	pins   []rules.Pin
	width  int
	height int
	theme  rules.Theme
}

type mapImage struct {
	png    []byte
	reason apix.Reason
}

func decodeMap(in apix.Input) (mapRequest, *apix.Error) {
	themes := rules.Themes()
	allowed := make([]string, len(themes))
	for i, theme := range themes {
		// Python lists light first in its error message.
		allowed[len(themes)-1-i] = string(theme)
	}
	size := rules.IntParam{Required: true, Bounded: true, Min: 64, Max: 1280}
	rawPins, badPins := rules.RequiredQuery("pins", in.Query("pins"))
	size.Name = "width"
	width, badWidth := rules.QueryInt(size, in.Query("width"))
	size.Name = "height"
	height, badHeight := rules.QueryInt(size, in.Query("height"))
	theme, badTheme := rules.QueryLiteral("theme", in.Query("theme"), allowed, string(rules.ThemeDark))
	if errs := rules.Collect(badPins, badWidth, badHeight, badTheme); errs != nil {
		return mapRequest{}, invalid(errs)
	}
	pins, ok := rules.ParsePins(rawPins)
	if !ok {
		return mapRequest{}, &apix.Error{
			Status: 400, Reason: ReasonMapPinsMalformed, Detail: "Invalid static map pin coordinates",
		}
	}
	return mapRequest{pins: pins, width: width, height: height, theme: rules.Theme(theme)}, nil
}

// unavailable is the one response for every render failure: the client draws its own
// offline canvas. The reason says which failure it was.
func unavailable(reason apix.Reason) *apix.Error {
	return &apix.Error{Status: 502, Reason: reason, Detail: "Static map is temporarily unavailable"}
}

// staticMap serves a rendered map: from the shared cache when it is there, otherwise by
// one paid render per distinct map (utils/static_map.py:394-471). Concurrent requests for
// the same map wait for the lock holder. Fall back to the offline canvas if no result arrives.
func (h handlers) staticMap(ctx context.Context, call apix.Call, req mapRequest) (mapImage, error) {
	width, height := rules.EffectiveDimensions(req.width, req.height)
	frame, fits := rules.FramePins(req.pins, width, height)
	if !fits {
		// Too spread out for this size even at the widest zoom. Nothing is cached for such
		// a request, so it is refused before the cache is asked.
		return mapImage{}, unavailable(ReasonMapPinsDoNotFit)
	}
	key := mapCacheKey(rules.CacheKeyPayload(req.pins, width, height, req.theme))
	render := RenderRequest{Pins: req.pins, Frame: frame, Width: width, Height: height, Theme: req.theme}
	if png, found := h.p.MapCache.Get(ctx, call, key); found {
		return mapImage{png: png, reason: ReasonMapCacheHit}, nil
	}
	switch h.p.MapCache.Lock(ctx, call, key) {
	case LockAcquired:
		defer h.p.MapCache.Unlock(ctx, call, key)
		// The previous holder may have finished between the miss and the lock.
		if png, found := h.p.MapCache.Get(ctx, call, key); found {
			return mapImage{png: png, reason: ReasonMapCacheHit}, nil
		}
	case LockHeld:
		png, found, err := h.awaitRender(ctx, call, key)
		if err != nil {
			return mapImage{}, err
		}
		if found {
			return mapImage{png: png, reason: ReasonMapCacheHit}, nil
		}
		return mapImage{}, unavailable(ReasonMapLockTimeout)
	case LockUnavailable:
		fallthrough
	default:
		return mapImage{}, unavailable(ReasonMapLockUnavailable)
	}
	return h.render(ctx, call, key, render)
}

// awaitRender polls the cache for the lock holder's result. found is false when the wait
// budget ran out; the error is the request's own cancellation.
func (h handlers) awaitRender(ctx context.Context, call apix.Call, key string) (png []byte, found bool, err error) {
	for range renderPolls {
		select {
		case <-ctx.Done():
			return nil, false, ctx.Err()
		case <-h.p.Clock.After(renderPollEvery):
		}
		if png, found := h.p.MapCache.Get(ctx, call, key); found {
			return png, true, nil
		}
	}
	return nil, false, nil
}

// render makes the paid call and caches a success. A failure is never cached.
func (h handlers) render(ctx context.Context, call apix.Call, key string, req RenderRequest) (mapImage, error) {
	png, err := h.p.Maps.Render(ctx, call, req)
	if err != nil {
		return mapImage{}, renderFailure(err)
	}
	h.p.MapCache.Put(ctx, call, key, png)
	return mapImage{png: png, reason: ReasonMapRendered}, nil
}

// renderFailure maps the adapter's typed error to the response. An error the adapter did
// not classify is returned as it is, so the shell counts it as unknown.
func renderFailure(err error) error {
	switch {
	case errors.Is(err, ErrMapKeyMissing):
		return unavailable(ReasonMapKeyMissing)
	case errors.Is(err, ErrMapProviderUnreachable):
		return unavailable(ReasonMapProviderUnreachable)
	case errors.Is(err, ErrMapProviderRejected):
		return unavailable(ReasonMapProviderRejected)
	case errors.Is(err, ErrMapProviderDegraded):
		return unavailable(ReasonMapProviderDegraded)
	case errors.Is(err, ErrMapRenderInvalid):
		return unavailable(ReasonMapRenderInvalid)
	}
	return err
}
