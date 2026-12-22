"""Static map vectors: pin parsing, sizes, frames, provider queries, float formatting.

Run through gen_vectors.py. Expected values are never typed by hand."""

import json
from typing import Any, Literal

from lift import lift, write


def static_map_vectors() -> None:
    import hashlib
    import math
    from typing import List, Literal, Optional, Tuple

    ns: dict[str, Any] = {
        'math': math,
        'json': json,
        'hashlib': hashlib,
        'List': List,
        'Tuple': Tuple,
        'Optional': Optional,
        'Literal': Literal,
    }
    lift(
        'backend/tests/unit/fixtures/static_map.py',
        {
            '_MAX_AXIS_PX',
            '_PIN_PRECISION',
            '_MAX_PINS',
            '_CACHE_VERSION',
            '_DARK_STYLES',
            '_LIGHT_STYLES',
            '_STYLES',
            '_SCALE',
            '_TILE_PX',
            '_STREET_ZOOM',
            '_FIT_MARGIN_PX',
            '_MAX_SIN_LATITUDE',
            'MapTheme',
            'MalformedPinsError',
            'PinsDoNotFitError',
            'parse_pins',
            '_world',
            '_wrapped',
            '_from_world',
            'frame_pins',
            'pin_pixels',
            'build_static_map_url',
            '_effective_dimensions',
            '_cache_key',
        },
        ns,
    )

    pin_inputs = [
        '37.7749,-122.4194',
        '37.77494,-122.41945|37.77496,-122.41941',
        '1,1|1,1|2,2',
        '2,2|1,1',
        ' 12.5 , 7 ',
        '+1.5,-0',
        '-0.00001,0.00004',
        '1e1,1E-1',
        '1_0,2_0.5_5',
        '.5,5.',
        '90,180|-90,-180',
        '90.00001,0',
        '0,180.1',
        'nan,0',
        'inf,0',
        '-infinity,0',
        '1e999,0',
        '',
        '|',
        '1,2|',
        '1,2,3',
        '1',
        'a,b',
        '1,',
        '1__0,2',
        '_1,2',
        '1_,2',
        '0x10,2',
        '1e,2',
        '1.2.3,4',
        '12.34565,0.00005',
        '0.12345,0.99995',
        '45.123449999,45.12345',
        '2.675,1.005',
        '\t3\n,\r4\x0b',
        '--1,2',
        '+-1,2',
        '1 0,2',
        '|'.join(f'{i},{i}' for i in range(60)),
        '|'.join(f'{i},{i}' for i in range(50)) + '|bad',
        '|'.join(f'{i},{i}' for i in range(49)) + '|bad',
        '5,5|4,9|4,-9|-3,0',
    ]
    rows = []
    for raw in pin_inputs:
        try:
            pins = ns['parse_pins'](raw)
        except ns['MalformedPinsError']:
            rows.append({'input': raw, 'ok': False})
            continue
        payload = json.dumps({'v': 4, 'pins': sorted(pins), 'w': 320, 'h': 200, 'theme': 'dark'}, sort_keys=True)
        rows.append(
            {
                'input': raw,
                'ok': True,
                'pins': [[repr(lat), repr(lng)] for lat, lng in pins],
                'payload': payload,
                'key': ns['_cache_key'](pins, 320, 200, 'dark'),
            }
        )
    write('pins.json', rows)

    dims = [(w, h) for w in (64, 65, 320, 639, 640, 641, 800, 999, 1279, 1280) for h in (64, 200, 640, 641, 1000, 1280)]
    write('dims.json', [{'w': w, 'h': h, 'out': list(ns['_effective_dimensions'](w, h))} for w, h in dims])

    frames = [
        ([(37.7749, -122.4194)], 320, 200),
        ([(37.7749, -122.4194), (37.7849, -122.4094)], 320, 200),
        ([(37.7749, -122.4194), (40.7128, -74.006)], 320, 200),
        ([(37.7749, -122.4194), (40.7128, -74.006)], 640, 640),
        ([(-33.8688, 151.2093), (51.5074, -0.1278)], 640, 400),
        ([(0.0, 179.9), (0.0, -179.9)], 320, 200),
        ([(10.0, 179.0), (12.0, -178.0), (11.0, 178.5)], 400, 300),
        ([(0.0, 0.0), (0.0, 180.0)], 320, 200),
        ([(0.0, -90.0), (0.0, 90.0)], 320, 200),
        ([(0.0, -180.0), (0.0, 0.0), (0.0, 180.0)], 640, 640),
        ([(85.0, 0.0), (-85.0, 0.0)], 64, 64),
        ([(90.0, 0.0), (-90.0, 10.0)], 640, 640),
        ([(89.9999, 0.0)], 64, 64),
        ([(1.0, 1.0), (1.0001, 1.0001)], 64, 64),
        ([(1.0, 1.0), (1.01, 1.0)], 64, 64),
        ([(48.8566, 2.3522), (48.8606, 2.3376), (48.853, 2.3499), (48.8738, 2.295)], 640, 426),
        ([(0.0, 0.0), (0.0, 120.0), (0.0, -120.0)], 640, 640),
        ([(-0.0, -0.0), (0.0001, 0.0001)], 320, 200),
    ]
    rows = []
    for pins, width, height in frames:
        row: dict[str, Any] = {'pins': [[repr(a), repr(b)] for a, b in pins], 'w': width, 'h': height}
        try:
            center, zoom = ns['frame_pins'](pins, width, height)
        except ns['PinsDoNotFitError']:
            row['fits'] = False
            rows.append(row)
            continue
        row['fits'] = True
        row['zoom'] = zoom
        row['center'] = [f'{center[0]:.6f}', f'{center[1]:.6f}']
        row['pixels'] = [[round(x), round(y)] for x, y in ns['pin_pixels'](pins, center, zoom, width, height)]
        row['url_dark'] = ns['build_static_map_url'](pins, width, height, 'KEY', 'dark')
        row['url_light'] = ns['build_static_map_url'](pins, width, height, 'KEY', 'light')
        rows.append(row)
    write('frames.json', rows)

    floats = [0.0, -0.0, 1.0, -1.5, 0.0001, 0.00001, 123456789.125, 1e16, 1e15, 1.5e-7, 37.7749, 1e22, 5e-324, 0.1]
    write('float_repr.json', [{'bits': float(v).hex(), 'repr': repr(float(v))} for v in floats])
