"""Generate the pin sprites the Go adapter embeds and the renders its tests expect.

Run from the repository root with the backend virtualenv and no cloud credentials:

    backend/.venv/bin/python backend-go/internal/adapters/edgestore/testdata/gen_pins.py

It executes ``_pin_sprite``, ``frame_pins``, ``pin_pixels`` and ``draw_pins`` lifted from
``backend/tests/unit/fixtures/static_map.py`` by name, so nothing connects to Redis or the provider.

Outputs:
- ``../pin_dark.png`` and ``../pin_light.png``: the sprite Python pastes at each pin. The Go
  adapter embeds them instead of redrawing the sprite, which is what makes its pixels
  Python's. Re-run this when ``_pin_sprite`` or its constants change.
- ``base_*.png``: synthetic stand-ins for a provider render (no real map data).
- ``want_*.png`` and ``draw.json``: what ``draw_pins`` returns for each case.
"""

import ast
import io
import json
import math
import pathlib
from functools import lru_cache
from typing import Any, List, Literal, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter

ROOT = pathlib.Path(__file__).resolve().parents[5]
OUT = pathlib.Path(__file__).resolve().parent
NAMES = {
    '_SCALE',
    '_TILE_PX',
    '_STREET_ZOOM',
    '_FIT_MARGIN_PX',
    '_PIN_RADIUS',
    '_PIN_RING',
    '_PIN_CENTER',
    '_PIN_INK',
    '_MAX_SIN_LATITUDE',
    'MapTheme',
    'PinsDoNotFitError',
    '_world',
    '_wrapped',
    '_from_world',
    'frame_pins',
    'pin_pixels',
    '_pin_sprite',
    'draw_pins',
}


def lift() -> dict[str, Any]:
    namespace: dict[str, Any] = {
        'math': math,
        'io': io,
        'lru_cache': lru_cache,
        'Image': Image,
        'ImageDraw': ImageDraw,
        'ImageFilter': ImageFilter,
        'List': List,
        'Tuple': Tuple,
        'Optional': Optional,
        'Literal': Literal,
    }
    tree = ast.parse((ROOT / 'backend/tests/unit/fixtures/static_map.py').read_text())
    keep = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in NAMES:
            keep.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in NAMES for t in node.targets):
            keep.append(node)
    found = {getattr(n, 'name', None) or n.targets[0].id for n in keep}
    if NAMES - found:
        raise SystemExit(f'not found in static_map.py: {sorted(NAMES - found)}')
    exec(compile(ast.Module(body=keep, type_ignores=[]), 'static_map.py', 'exec'), namespace)
    return namespace


def palette_base(width: int, height: int, theme: str) -> bytes:
    """An 8-bit palette PNG in a few greys, the kind of image the provider sends."""
    greys = [22, 27, 29, 42, 59, 124] if theme == 'dark' else [234, 228, 224, 255, 201, 118]
    image = Image.new('P', (width, height))
    palette: list[int] = []
    for grey in greys:
        palette += [grey, grey, grey]
    image.putpalette(palette + [0] * (768 - len(palette)))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = ((x // 16) + (y // 12) * 2 + (x * y) // 4096) % len(greys)
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue()


def truecolor_base(width: int, height: int) -> bytes:
    """An RGB PNG with far more than 256 colours, so the result cannot be an 8-bit palette."""
    image = Image.new('RGB', (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = ((x * 7) % 256, (y * 5) % 256, (x + y) % 256)
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue()


def rgba_base(width: int, height: int) -> bytes:
    """An RGBA PNG with partly transparent pixels: Python drops the alpha and keeps the colour."""
    image = Image.new('RGBA', (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = (40 + x % 3, 40 + y % 3, 44, 255 if (x + y) % 5 else 100)
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue()


def main() -> None:
    ns = lift()
    for theme in ('dark', 'light'):
        ns['_pin_sprite'](theme).save(OUT.parent / f'pin_{theme}.png', format='PNG')

    cases = [
        ('one_dark', 'palette', 64, 64, 'dark', [(37.7749, -122.4194)]),
        ('one_light', 'palette', 64, 64, 'light', [(37.7749, -122.4194)]),
        ('two_dark', 'palette', 320, 200, 'dark', [(37.7749, -122.4194), (37.7849, -122.4094)]),
        (
            'four_light',
            'palette',
            320,
            200,
            'light',
            [(48.853, 2.3499), (48.8566, 2.3522), (48.8606, 2.3376), (48.8738, 2.295)],
        ),
        ('overlap_dark', 'palette', 64, 64, 'dark', [(1.0, 1.0), (1.0001, 1.0001)]),
        ('edge_dark', 'palette', 64, 64, 'dark', [(1.0, 1.0), (1.01, 1.0)]),
        ('truecolor_dark', 'truecolor', 320, 200, 'dark', [(37.7749, -122.4194), (40.7128, -74.006)]),
        ('rgba_light', 'rgba', 64, 64, 'light', [(10.0, 10.0)]),
    ]
    rows = []
    for name, kind, width, height, theme, pins in cases:
        size = (width * ns['_SCALE'], height * ns['_SCALE'])
        if kind == 'palette':
            base = palette_base(*size, theme)
        elif kind == 'truecolor':
            base = truecolor_base(*size)
        else:
            base = rgba_base(*size)
        want = ns['draw_pins'](base, pins, width, height, theme)
        (OUT / f'base_{name}.png').write_bytes(base)
        (OUT / f'want_{name}.png').write_bytes(want)
        center, zoom = ns['frame_pins'](pins, width, height)
        with Image.open(io.BytesIO(want)) as result:
            mode = result.mode
        rows.append(
            {
                'name': name,
                'width': width,
                'height': height,
                'theme': theme,
                'pins': [[repr(lat), repr(lng)] for lat, lng in pins],
                'center': [repr(center[0]), repr(center[1])],
                'zoom': zoom,
                'want_mode': mode,
            }
        )
    (OUT / 'draw.json').write_text(json.dumps(rows, indent=1, sort_keys=True) + '\n')
    print('wrote', len(rows), 'cases and 2 sprites')


if __name__ == '__main__':
    main()
