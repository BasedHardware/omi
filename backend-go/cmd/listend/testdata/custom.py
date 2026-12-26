"""Record app-supplied utterances without raw audio or a managed provider."""
import asyncio
import json

from live import main, record_cases


async def custom(db, url):
    inputs = []
    for provider in [None, 'onDeviceWhisper', 'localWhisper', 'customLive', '']:
        message = dict(type='suggested_transcript', segments=[
            dict(text='Test', start=.01, end=.18, speaker='SPEAKER_00', is_user=False, person_id=None)])
        if provider is not None:
            message['stt_provider'] = provider
        inputs.append(('custom', json.dumps(message)))
    inputs.append(('custom', '{"type":"suggested_transcript","segments":[]}'))
    await record_cases(db, url, inputs, 'custom.json')


asyncio.run(main(custom))
