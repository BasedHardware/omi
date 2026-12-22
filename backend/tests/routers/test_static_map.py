"""Static map parsing, rendering and cache tests."""

import asyncio
import io
from types import SimpleNamespace

import pytest

import utils.static_map as static_map_mod

# The real drawing, kept before any test swaps it for a passthrough.
_REAL_DRAW_PINS = static_map_mod.draw_pins

# utils/static_map.py: parsing, URL shape, cache
# ---------------------------------------------------------------------------


def test_parse_pins_quantizes_dedupes_and_sorts():
    pins = static_map_mod.parse_pins('37.78494,-122.40944|37.77491,-122.41941|37.774912,-122.419418')
    # First two are distinct places; the third quantizes onto the second.
    assert pins == [(37.7749, -122.4194), (37.7849, -122.4094)]


def test_parse_pins_caps_at_50():
    raw = '|'.join(f'{i / 100:.2f},0.0' for i in range(80))
    assert len(static_map_mod.parse_pins(raw)) == 50


def test_parse_pins_rejects_out_of_bounds_coordinates_before_quantization():
    # Coordinates just outside legal [-90, 90] and [-180, 180] bounds must not
    # round onto the legal boundary and get accepted.
    for bad in ['90.00004,0', '-90.00004,0', '0,180.00004', '0,-180.00004']:
        with pytest.raises(static_map_mod.MalformedPinsError, match='pin coordinates out of bounds'):
            static_map_mod.parse_pins(bad)

    # Exact boundary coordinates remain legal and quantize properly.
    assert static_map_mod.parse_pins('90.0,180.0') == [(90.0, 180.0)]
    assert static_map_mod.parse_pins('-90.0,-180.0') == [(-90.0, -180.0)]


def test_single_pin_url_centers_at_street_zoom_without_a_provider_marker():
    url = static_map_mod.build_static_map_url([(37.7749, -122.4194)], 300, 150, 'k-test')
    assert 'center=37.774900,-122.419400' in url
    assert 'zoom=15' in url
    assert 'visible=' not in url
    assert 'markers=' not in url, 'the pin is drawn by draw_pins, not the provider'


def test_multi_pin_url_is_framed_here_with_the_given_size():
    # Callers normalize dimensions before building (see _effective_dimensions);
    # the builder passes them through.
    pins = [(37.7749, -122.4194), (37.7849, -122.4094)]
    url = static_map_mod.build_static_map_url(pins, 640, 640, 'k-test')
    (latitude, longitude), zoom = static_map_mod.frame_pins(pins, 640, 640)
    assert f'center={latitude:.6f},{longitude:.6f}&zoom={zoom}' in url
    assert 'size=640x640' in url
    assert 'visible=' not in url
    assert 'markers=' not in url


def test_light_theme_url_uses_the_light_styles():
    pins = [(37.7749, -122.4194), (37.7849, -122.4094)]
    light = static_map_mod.build_static_map_url(pins, 300, 150, 'k-test', 'light')
    dark = static_map_mod.build_static_map_url(pins, 300, 150, 'k-test', 'dark')

    assert 'style=element:geometry%7Ccolor:0xeaeaea' in light
    assert 'style=element:geometry%7Ccolor:0x161616' in dark
    for style in static_map_mod._LIGHT_STYLES:
        assert style in light
    for style in static_map_mod._DARK_STYLES:
        assert style in dark
    # Without a theme the URL is the dark one, the only render older builds know.
    assert static_map_mod.build_static_map_url(pins, 300, 150, 'k-test') == dark


def test_worst_case_url_stays_well_inside_the_provider_limit():
    # 16,384 characters is the Maps Static API URL limit; see build_static_map_url. Pins are
    # not in the URL, so the longest one has the longest centre and zoom (one pin at the far
    # corner, at street zoom) or the most pins (the cap, at the longest legal coordinates).
    corner = [(-89.9999, -179.9999)]
    capped = [(-89.9999, -179.9999 + i) for i in range(static_map_mod._MAX_PINS)]
    for pins in (corner, capped):
        for theme in ('light', 'dark'):
            assert len(static_map_mod.build_static_map_url(pins, 640, 640, 'k' * 39, theme)) < 8000


def test_each_theme_has_its_own_cache_entry():
    pins = [(37.7749, -122.4194)]
    assert static_map_mod._cache_key(pins, 300, 150, 'light') != static_map_mod._cache_key(pins, 300, 150, 'dark')
    assert static_map_mod._cache_key(pins, 300, 150) == static_map_mod._cache_key(pins, 300, 150, 'dark')


def test_effective_dimensions_scale_proportionally_and_share_the_cache_entry():
    # One proportional factor, not independent clamps: aspect preserved, and
    # every request that differs only by scale normalizes onto one cache key
    # (fetch_static_map computes the key from the normalized size).
    assert static_map_mod._effective_dimensions(1280, 300) == (640, 150)
    assert static_map_mod._effective_dimensions(300, 1280) == (150, 640)
    assert static_map_mod._effective_dimensions(1280, 1280) == (640, 640)
    assert static_map_mod._effective_dimensions(300, 150) == (300, 150)  # already in bounds
    pins = [(37.7749, -122.4194)]
    assert static_map_mod._cache_key(
        pins, *static_map_mod._effective_dimensions(1280, 300)
    ) == static_map_mod._cache_key(pins, 640, 150)


class _AsyncNull:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None, nx=False):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    def delete(self, key):
        self.store.pop(key, None)


def _fake_response(status_code=200, content=b'png-bytes', content_type='image/png', warning=None):
    headers = {'content-type': content_type}
    if warning is not None:
        headers['X-Staticmap-API-Warning'] = warning
    return SimpleNamespace(status_code=status_code, headers=headers, content=content)


def _patch_environment(monkeypatch, response=None, redis=None, delay=0.0):
    monkeypatch.setenv('GOOGLE_MAPS_API_KEY', 'k-test')
    fake_redis = redis if redis is not None else _FakeRedis()

    async def passthrough_run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    captured = {'url': None, 'provider_calls': 0}

    def _get_client():
        async def _get(url):
            captured['url'] = url
            captured['provider_calls'] += 1
            if delay:
                await asyncio.sleep(delay)
            return response if response is not None else _fake_response()

        return SimpleNamespace(get=_get)

    monkeypatch.setattr(static_map_mod, 'r', fake_redis)
    monkeypatch.setattr(static_map_mod, 'run_blocking', passthrough_run_blocking)
    # These tests cover caching and locking with fake bytes; drawing the pins has its own tests.
    monkeypatch.setattr(static_map_mod, 'draw_pins', lambda image, *_: image)
    monkeypatch.setattr(static_map_mod, 'get_maps_client', _get_client)
    monkeypatch.setattr(static_map_mod, 'get_maps_semaphore', _AsyncNull)
    return fake_redis, captured


@pytest.mark.asyncio
async def test_cache_hit_returns_bytes_without_calling_the_provider(monkeypatch):
    redis, captured = _patch_environment(monkeypatch, response=_fake_response(content=b'should-not-be-fetched'))
    redis.store[static_map_mod._cache_key([(37.7749, -122.4194)], 300, 150)] = b'cached-png'

    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150)

    assert result == b'cached-png'
    assert captured['url'] is None  # no upstream call on a hit


@pytest.mark.asyncio
async def test_cache_miss_fetches_caches_and_returns_bytes(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)
    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150)

    assert result == b'png-bytes'
    assert 'maps.googleapis.com/maps/api/staticmap' in captured['url']
    assert 'key=k-test' in captured['url']
    assert static_map_mod._cache_key([(37.7749, -122.4194)], 300, 150) in redis.store
    assert redis.store[static_map_mod._cache_key([(37.7749, -122.4194)], 300, 150)] == b'png-bytes'
    # The render lock is released after the render.
    assert f"{static_map_mod._cache_key([(37.7749, -122.4194)], 300, 150)}:render-lock" not in redis.store


@pytest.mark.asyncio
async def test_light_and_dark_render_and_cache_separately(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)
    pins = [(37.7749, -122.4194)]

    await static_map_mod.fetch_static_map(pins, 300, 150, 'light')
    assert 'style=element:geometry%7Ccolor:0xeaeaea' in captured['url']
    await static_map_mod.fetch_static_map(pins, 300, 150, 'dark')
    assert 'style=element:geometry%7Ccolor:0x161616' in captured['url']
    # A repeat of either theme is a hit; the other theme never serves it.
    await static_map_mod.fetch_static_map(pins, 300, 150, 'light')

    assert captured['provider_calls'] == 2
    assert static_map_mod._cache_key(pins, 300, 150, 'light') in redis.store
    assert static_map_mod._cache_key(pins, 300, 150, 'dark') in redis.store


@pytest.mark.asyncio
async def test_oversized_request_normalizes_onto_the_shared_cache_entry(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)
    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 1280, 300)

    assert result == b'png-bytes'
    assert 'size=640x150' in captured['url']  # proportional scale, aspect preserved
    # Stored under the normalized key — a later in-bounds request for the same
    # pin set is a hit.
    assert static_map_mod._cache_key([(37.7749, -122.4194)], 640, 150) in redis.store
    again = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 640, 150)
    assert again == b'png-bytes'
    assert captured['provider_calls'] == 1


@pytest.mark.asyncio
async def test_concurrent_misses_render_once_and_share_the_result(monkeypatch):
    monkeypatch.setattr(static_map_mod, '_RENDER_POLL_INTERVAL_SECONDS', 0.02)
    _redis, captured = _patch_environment(monkeypatch, delay=0.05)  # slow render, observable lock

    results = await asyncio.gather(
        static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150),
        static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150),
    )

    assert results == [b'png-bytes', b'png-bytes']  # both callers served
    assert captured['provider_calls'] == 1  # one render, not a stampede


@pytest.mark.asyncio
async def test_lock_holder_elsewhere_waiter_polls_until_the_hit_appears(monkeypatch):
    monkeypatch.setattr(static_map_mod, '_RENDER_POLL_INTERVAL_SECONDS', 0.02)
    redis, captured = _patch_environment(monkeypatch)
    pins = [(37.7749, -122.4194)]
    key = static_map_mod._cache_key(pins, 300, 150)
    # Another renderer holds the lock…
    redis.store[f'{key}:render-lock'] = '1'

    async def _holder_finishes():
        await asyncio.sleep(0.05)
        redis.store[key] = b'holder-png'

    holder = asyncio.create_task(_holder_finishes())
    result = await static_map_mod.fetch_static_map(pins, 300, 150)

    assert result == b'holder-png'  # served from the cache the holder wrote
    assert captured['provider_calls'] == 0  # the waiter never called the provider
    assert f'{key}:render-lock' in redis.store  # and never released someone else's lock
    await holder


@pytest.mark.asyncio
async def test_lock_wait_timeout_leaves_rendering_to_the_lock_holder(monkeypatch):
    monkeypatch.setattr(static_map_mod, '_RENDER_POLL_INTERVAL_SECONDS', 0.02)
    monkeypatch.setattr(static_map_mod, '_RENDER_WAIT_TIMEOUT_SECONDS', 0.06)
    redis, captured = _patch_environment(monkeypatch)
    pins = [(37.7749, -122.4194)]
    key = static_map_mod._cache_key(pins, 300, 150)
    redis.store[f'{key}:render-lock'] = '1'  # a wedged holder that never writes

    result = await static_map_mod.fetch_static_map(pins, 300, 150)

    assert result is None
    assert captured['provider_calls'] == 0
    assert f'{key}:render-lock' in redis.store  # still not our lock to release


@pytest.mark.asyncio
async def test_unavailable_render_lock_uses_the_client_fallback(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)

    def unavailable(*args, **kwargs):
        raise ConnectionError('fixture cache unavailable')

    monkeypatch.setattr(redis, 'get', unavailable)
    monkeypatch.setattr(redis, 'set', unavailable)

    assert await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150) is None
    assert captured['provider_calls'] == 0


@pytest.mark.asyncio
async def test_same_pin_set_different_order_hits_the_same_cache_entry(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)
    await static_map_mod.fetch_static_map([(37.7749, -122.4194), (37.7849, -122.4094)], 300, 150)

    reordered = await static_map_mod.fetch_static_map([(37.7849, -122.4094), (37.7749, -122.4194)], 300, 150)

    assert reordered == b'png-bytes'
    assert captured['url'] is not None  # first call fetched…
    # …and the reordered call was served from cache (only one fetch happened).
    assert len([k for k in redis.store]) == 1


@pytest.mark.asyncio
async def test_provider_error_status_is_returned_as_none_and_not_cached(monkeypatch):
    redis, _ = _patch_environment(monkeypatch, response=_fake_response(status_code=403, content_type='text/html'))

    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150)

    assert result is None
    assert redis.store == {}  # failures are never cached


@pytest.mark.asyncio
async def test_degraded_render_with_provider_warning_header_is_none_and_not_cached(monkeypatch):
    # Google serves the authorization / "for development purposes only" watermark
    # as a normal HTTP 200 image/png, flagged only by X-Staticmap-API-Warning.
    # Treat it as a failure so a single poisoned render is never cached and
    # shared to every user for the whole cache TTL.
    redis, _ = _patch_environment(monkeypatch, response=_fake_response(warning='For development purposes only'))

    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150)

    assert result is None
    assert redis.store == {}  # degraded renders are never cached


@pytest.mark.asyncio
async def test_missing_api_key_returns_none(monkeypatch):
    _patch_environment(monkeypatch)
    monkeypatch.delenv('GOOGLE_MAPS_API_KEY', raising=False)
    assert await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150) is None


@pytest.mark.asyncio
async def test_redis_write_failure_still_returns_the_image(monkeypatch):
    class _BrokenSetRedis(_FakeRedis):
        def set(self, key, value, ex=None, nx=False):
            if nx:
                return super().set(key, value, ex=ex, nx=nx)
            raise RuntimeError('redis down')

    _patch_environment(monkeypatch, redis=_BrokenSetRedis(), response=_fake_response())
    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150)
    assert result == b'png-bytes'


# --- The pin: the app's dot, drawn onto the render where each pin lands ---


def _render_png(width=300, height=150, color=(234, 234, 234)):
    from PIL import Image

    out = io.BytesIO()
    Image.new('RGB', (width * 2, height * 2), color).save(out, format='PNG')
    return out.getvalue()


def test_several_pins_are_framed_a_margin_inside_the_render():
    pins = sorted([(40.7233, -74.0030), (40.7411, -73.9897), (40.7580, -73.9855)])
    center, zoom = static_map_mod.frame_pins(pins, 350, 200)
    margin = static_map_mod._FIT_MARGIN_PX * 2
    for x, y in static_map_mod.pin_pixels(pins, center, zoom, 350, 200):
        assert margin - 1 <= x <= 700 - margin + 1
        assert margin - 1 <= y <= 400 - margin + 1
    # One zoom closer would push a pin past the margin, so the frame is as close as it can be.
    tighter = static_map_mod.pin_pixels(pins, center, zoom + 1, 350, 200)
    assert any(not (margin <= x <= 700 - margin and margin <= y <= 400 - margin) for x, y in tighter)
    # Two pins a street apart stay at street zoom rather than zooming in further.
    assert static_map_mod.frame_pins([(40.7233, -74.0030), (40.7234, -74.0029)], 350, 200)[1] == 15


def test_pins_either_side_of_the_antimeridian_frame_as_neighbours():
    # Two Fiji pins about 2 km apart, one each side of 180 degrees.
    pins = [(-17.0, -179.99), (-17.0, 179.99)]
    center, zoom = static_map_mod.frame_pins(pins, 300, 150)

    assert zoom >= 13
    assert abs(abs(center[1]) - 180) < 1e-6
    (x1, y1), (x2, y2) = static_map_mod.pin_pixels(pins, center, zoom, 300, 150)
    margin = static_map_mod._FIT_MARGIN_PX * 2
    for x in (x1, x2):
        assert margin - 1 <= x <= 600 - margin + 1
    assert abs((x1 + x2) / 2 - 300) < 1 and abs(y1 - 150) < 1e-6 and abs(y2 - 150) < 1e-6


def test_pins_that_do_not_fit_even_at_zoom_0_are_refused():
    # London and Sydney cannot both sit inside a 64-pixel-tall frame at any zoom.
    with pytest.raises(static_map_mod.PinsDoNotFitError):
        static_map_mod.frame_pins([(51.5072, -0.1276), (-33.8688, 151.2093)], 64, 64)


@pytest.mark.asyncio
async def test_a_render_whose_pins_do_not_fit_is_not_fetched_served_or_cached(monkeypatch):
    redis, captured = _patch_environment(monkeypatch)
    pins = [(-33.8688, 151.2093), (51.5072, -0.1276)]

    assert await static_map_mod.fetch_static_map(pins, 64, 64, 'dark') is None
    assert captured['provider_calls'] == 0
    assert static_map_mod._cache_key(pins, 64, 64, 'dark') not in redis.store


def test_latitudes_past_web_mercator_land_on_its_edge():
    assert static_map_mod._world(89.9, 0)[1] == pytest.approx(0, abs=1e-12)
    assert static_map_mod._world(-89.9, 0)[1] == pytest.approx(1, abs=1e-12)
    assert static_map_mod._world(85.05, 0)[1] > 0
    assert static_map_mod._world(0, 0) == (0.5, 0.5)


def test_the_pin_is_a_dot_in_the_theme_ink_drawn_where_it_lands():
    from PIL import Image

    pins = [(37.7749, -122.4194)]
    for theme, ink, ring in (('light', (0, 0, 0), (255, 255, 255)), ('dark', (255, 255, 255), (0, 0, 0))):
        drawn = Image.open(io.BytesIO(static_map_mod.draw_pins(_render_png(), pins, 300, 150, theme))).convert('RGB')
        assert drawn.size == (600, 300)
        assert drawn.getpixel((300, 150)) == ring, f'{theme}: the centre dot'
        assert drawn.getpixel((300 + 11, 150)) == ink, f'{theme}: the disc'
        assert drawn.getpixel((300 + 19, 150)) == ring, f'{theme}: the ring'
        assert drawn.getpixel((40, 40)) == (234, 234, 234), f'{theme}: the map elsewhere is untouched'


def test_a_pin_near_the_edge_is_clipped_not_an_error():
    pins = [(37.7749, -122.4194), (37.7749, -122.3)]
    assert static_map_mod.draw_pins(_render_png(), pins, 300, 150, 'dark').startswith(b'\x89PNG')


def test_a_render_of_another_size_is_refused_rather_than_pinned_in_the_wrong_place():
    from PIL import Image

    one_x = io.BytesIO()
    Image.new('RGB', (300, 150), (234, 234, 234)).save(one_x, format='PNG')
    with pytest.raises(ValueError):
        static_map_mod.draw_pins(one_x.getvalue(), [(37.7749, -122.4194)], 300, 150, 'light')


def test_the_drawn_render_stays_8_bit_without_changing_a_pixel():
    from PIL import Image, ImageChops

    # The provider's format=png is an 8-bit palette image; a grey ramp stands in for one.
    render = Image.linear_gradient('L').resize((600, 300)).convert('RGB').quantize(64)
    source = io.BytesIO()
    render.save(source, format='PNG')
    pins = [(37.7749, -122.4194), (37.7760, -122.4180)]

    drawn = Image.open(io.BytesIO(static_map_mod.draw_pins(source.getvalue(), pins, 300, 150, 'light')))

    assert drawn.mode == 'P'
    expected = render.convert('RGB')
    sprite = static_map_mod._pin_sprite('light')
    center, zoom = static_map_mod.frame_pins(pins, 300, 150)
    for x, y in static_map_mod.pin_pixels(pins, center, zoom, 300, 150):
        expected.paste(sprite, (round(x) - sprite.width // 2, round(y) - sprite.width // 2), sprite)
    assert ImageChops.difference(drawn.convert('RGB'), expected).getbbox() is None


def test_a_render_with_more_than_256_colours_stays_24_bit():
    from PIL import Image

    noise = Image.merge('RGB', [Image.effect_noise((600, 300), 64) for _ in range(3)])
    source = io.BytesIO()
    noise.save(source, format='PNG')

    drawn = Image.open(
        io.BytesIO(static_map_mod.draw_pins(source.getvalue(), [(37.7749, -122.4194)], 300, 150, 'dark'))
    )

    assert drawn.mode == 'RGB'


@pytest.mark.asyncio
async def test_a_render_whose_pins_cannot_be_drawn_is_not_served_or_cached(monkeypatch):
    redis, _ = _patch_environment(monkeypatch)

    def broken(*_):
        raise OSError('cannot identify image file')

    monkeypatch.setattr(static_map_mod, 'draw_pins', broken)
    result = await static_map_mod.fetch_static_map([(37.7749, -122.4194)], 300, 150, 'light')

    assert result is None
    assert static_map_mod._cache_key([(37.7749, -122.4194)], 300, 150, 'light') not in redis.store


@pytest.mark.asyncio
async def test_the_render_path_draws_the_pins_on_the_provider_image(monkeypatch):
    redis, _ = _patch_environment(monkeypatch, response=_fake_response(content=_render_png()))
    monkeypatch.setattr(static_map_mod, 'draw_pins', _REAL_DRAW_PINS)
    pins = [(37.7749, -122.4194)]

    result = await static_map_mod.fetch_static_map(pins, 300, 150, 'light')

    from PIL import Image

    assert Image.open(io.BytesIO(result)).convert('RGB').getpixel((300 + 11, 150)) == (0, 0, 0)
    assert redis.store[static_map_mod._cache_key(pins, 300, 150, 'light')] == result
