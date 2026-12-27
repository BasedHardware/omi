"""Record support metrics, diagnostic uploads and chat events."""

import os
from pathlib import Path
from types import SimpleNamespace


def fair_use_metrics(run: SimpleNamespace):
    if not run.case['given'].get('observe_fair_use'):
        return lambda: None
    from utils.metrics import OMI_FALLBACK_TOTAL
    from utils.observability.fair_use import STAGE_DECAY_TOTAL, STAGE_DWELL_SECONDS

    def finish():
        return [
            {'name': sample.name, 'labels': sample.labels, 'value': sample.value}
            for metric in (STAGE_DWELL_SECONDS, STAGE_DECAY_TOTAL, OMI_FALLBACK_TOTAL)
            for family in metric.collect()
            for sample in family.samples
            if sample.value and not sample.name.endswith('_created')
        ]

    return finish


def diagnostic_objects(run: SimpleNamespace):
    if run.case['unit'] != 'device-diagnostics':
        return lambda: None
    import base64

    from fakes.storage import FakeBlob, get_storage_dir
    from utils.other import device_diagnostics_storage, storage

    # The emulator bucket is local. Exercise the same two Firestore checks
    # as a concrete bucket before writing to the fake.
    os.environ.update(OMI_ENV_STAGE='test', PROVIDER_MODE='test')
    storage.uses_real_gcs_bucket = lambda bucket: True
    given = run.case['given']

    def ticket(n):
        # Ticket generation is after admission and before the external write fence.
        if marker := given.get('deletion_at_ticket'):
            run.emulator.seed(marker)
        return given['ticket']

    device_diagnostics_storage.secrets = SimpleNamespace(token_hex=ticket)
    if failure := given.get('fail_upload'):
        upload = FakeBlob.upload_from_string

        def fail_upload(blob, *args, **kwargs):
            target = 'index' if blob.name.startswith('diagnostics/tickets/') else 'bundle'
            if target == failure:
                raise OSError('synthetic upload failure')
            return upload(blob, *args, **kwargs)

        FakeBlob.upload_from_string = fail_upload
    bucket = Path(get_storage_dir()) / storage.get_private_cloud_sync_bucket().name

    def finish():
        return {
            str(p.relative_to(bucket)): base64.b64encode(p.read_bytes()).decode()
            for p in bucket.rglob('*')
            if p.is_file()
        }

    return finish


def chat_events(run: SimpleNamespace):
    def finish():
        if run.case['when']['path'] != '/v2/desktop/messages' or run.case['when']['method'] != 'POST':
            return None
        from utils.metrics import OMI_PRODUCT_EVENT_TOTAL

        return [
            sample.labels
            for metric in OMI_PRODUCT_EVENT_TOTAL.collect()
            for sample in metric.samples
            if sample.name == 'omi_product_event_total' and sample.labels['event'] == 'chat_message_sent'
            for _ in range(int(sample.value))
        ]

    return finish
