"""Attribute every metered operation targeting an owner's batch privacy document."""

from collections import Counter, defaultdict
from contextlib import contextmanager
import sys
from threading import Lock
from unittest.mock import patch


class PrivacySources:
    def __init__(self):
        self.counts = Counter()
        self.lock = Lock()

    def record(self, operation, site, count=1):
        if count:
            with self.lock:
                self.counts[operation, site] += count

    def rows(self):
        with self.lock:
            return [
                {'operation': op, 'call_site': site, 'count': count}
                for (op, site), count in sorted(self.counts.items())
            ]


def privacy_call_site(*, write=False):
    write_probe = sys.modules.get('database.firestore_write_probe') if write else None
    frame = sys._getframe(1)
    fallback = ''
    while frame:
        module = frame.f_globals.get('__name__', '')
        name = frame.f_code.co_name
        if (
            module.startswith(('database.', 'utils.', 'routers.', 'llm_gateway.'))
            and module
            not in {
                'database.firestore_document_probe',
                'database.firestore_write_probe',
                'database.privacy_check_metrics',
            }
            and not (write_probe and write_probe._is_write_plumbing(module, name))
        ):
            site = f'{module}::{frame.f_code.co_qualname}'
            if not fallback:
                fallback = site
            if not (
                (
                    module == 'database.batch_pipeline_privacy'
                    and frame.f_code.co_qualname.startswith(
                        ('_assert_batch_write_allowed', 'assert_batch_write_allowed')
                    )
                )
                or (module == 'database._client' and name == 'run_transactional')
                or (write and module == 'database.transcript_pointer' and name.startswith('run_preloaded_'))
                or (
                    write
                    and module == 'database.transcript_multipart'
                    and frame.f_code.co_qualname == 'bounded_read_attempt.<locals>.read'
                )
            ):
                return site
        frame = frame.f_back
    return fallback


@contextmanager
def observe_python(metrics, state_type):
    """Instrument the existing SDK meter in either source tree without replacing it."""
    sources = defaultdict(PrivacySources)
    before_wipe = {}
    invoke = metrics._invoke_rpc
    capture = state_type.capture_before_erasure

    def record(state, method, read_methods, call, client, *args, **kwargs):
        path = getattr(state, 'batch_privacy_document_path', None)
        if not path:
            return invoke(state, method, read_methods, call, client, *args, **kwargs)
        trace = sources[state.case['name']]
        request = metrics._request(args, kwargs)
        if reads := metrics.batch_privacy_read_count(path, method, request):
            trace.record('reads', privacy_call_site(), reads)
        result = invoke(state, method, read_methods, call, client, *args, **kwargs)
        if method in {'commit', 'batch_write'}:
            for write in metrics._writes(request):
                if metrics._matches_document_path(path, metrics._write_document_name(write)):
                    trace.record('deletes' if metrics._delete_write(write) else 'writes', privacy_call_site(write=True))
        elif method in {'create_document', 'update_document', 'delete_document'}:
            if metrics._matches_document_path(path, metrics.direct_write_document_name(method, request)):
                trace.record('deletes' if method == 'delete_document' else 'writes', privacy_call_site(write=True))
        return result

    def capture_trace(state):
        before_wipe[state.case['name']] = sources[state.case['name']].rows()
        return capture(state)

    def annotate(results, side):
        for result in results:
            observation = result.get(side)
            if observation is None:
                continue
            name = result['name']
            observation['batch_privacy_operation_sources'] = sources[name].rows() + observation.get(
                'go_evidence', {}
            ).get('batch_privacy_operation_sources', [])
            if before := observation.get('before_erasure'):
                before['batch_privacy_operation_sources'] = before_wipe[name] + before.pop(
                    'go_batch_privacy_operation_sources', []
                )

    with patch.object(metrics, '_invoke_rpc', record), patch.object(
        state_type, 'capture_before_erasure', capture_trace
    ):
        yield annotate
