"""Connect a registry endpoint through the existing Modulate socket protocol."""

from __future__ import annotations

from utils.stt_cap_dispatch import live_provider

import asyncio
import os
from urllib.parse import urlencode

import websockets.legacy.client as websockets

from utils.stt.live_router import connecting_target
from utils.stt.modulate_terms import send_modulate_config
from utils.stt import streaming


@live_provider('modulate', 1)
async def connect_modulate(callback, sample_rate, language, custom_terms=None):
    target = connecting_target.get()
    if target is None or target.endpoint is None:
        socket = await streaming.process_audio_modulate(callback, sample_rate, language, custom_terms=custom_terms)
        setattr(socket, 'routing_endpoint', None)
        return socket
    key = os.getenv('MODULATE_API_KEY')
    if not key:
        raise ValueError('Modulate credential missing')
    params = {
        'api_key': key,
        'speaker_diarization': 'true',
        'partial_results': 'true',
        'sample_rate': str(sample_rate),
        'audio_format': 's16le',
        'num_channels': '1',
    }
    if language and language != 'multi':
        params['language'] = language
    try:
        ws = await websockets.connect(target.endpoint + '?' + urlencode(params), ping_timeout=10, ping_interval=10)
    except Exception as error:
        # A routed (registry endpoint) dial must classify account-state
        # refusals exactly like the default-endpoint dial: a 402 / 429
        # "insufficient credits" answer on a canary lane would otherwise
        # re-dial the dead account every cooldown (GLM review round 1, P2).
        streaming.log_connect_rejection('modulate', error)
        typed_failure = streaming.typed_modulate_connect_failure(error)
        if typed_failure is not None:
            raise typed_failure from error
        raise
    await send_modulate_config(ws, custom_terms)
    socket = streaming.SafeModulateSocket(ws, callback, asyncio.get_running_loop())
    setattr(socket, 'routing_endpoint', target.endpoint)
    return socket
