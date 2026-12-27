"""omi_log_exception_events_total: logged event/exception_type pairs (SCA-7910 error-loop alarm)."""

import logging

import pytest

from scripts.check_prometheus_gmp_keep import effective_rules
from utils.observability import exception_events as ee


def _value(event, exception_type):
    return ee.EXCEPTION_EVENTS.labels(event=event, exception_type=exception_type)._value.get()


@pytest.fixture(autouse=True)
def _isolated_pairs(monkeypatch):
    monkeypatch.setattr(ee, '_pairs', set())


@pytest.fixture
def installed():
    previous = logging.getLogRecordFactory()
    previous_installed = ee._installed_factory
    ee._installed_factory = None
    ee.install()
    yield
    logging.setLogRecordFactory(previous)
    ee._installed_factory = previous_installed


def test_counts_the_cleanup_retry_line_by_event_and_type(installed):
    logger = logging.getLogger('test.exception_events.cleanup')
    before = _value('batch_cleanup', 'KeyError')
    logger.error('event=batch_cleanup outcome=retry exception_type=%s', type(KeyError('uri')).__name__)
    logger.error('event=batch_cleanup outcome=retry exception_type=%s', 'KeyError')
    assert _value('batch_cleanup', 'KeyError') == before + 2


def test_counts_warnings_and_ignores_info(installed):
    logger = logging.getLogger('test.exception_events.levels')
    logger.setLevel(logging.DEBUG)
    before = _value('batch_vendor_overflow_move', 'BatchPrivacyBlocked')
    logger.info('event=batch_vendor_overflow_move outcome=error exception_type=%s', 'BatchPrivacyBlocked')
    assert _value('batch_vendor_overflow_move', 'BatchPrivacyBlocked') == before
    logger.warning('event=batch_vendor_overflow_move outcome=error exception_type=%s', 'BatchPrivacyBlocked')
    assert _value('batch_vendor_overflow_move', 'BatchPrivacyBlocked') == before + 1


@pytest.mark.parametrize(
    'msg, args',
    [
        ('event=%s outcome=error exception_type=%s', ('batch_cleanup', 'KeyError')),  # event not a literal
        ('event=batch_%s exception_type=%s', ('cleanup', 'KeyError')),  # partly templated event
        ('outcome=error exception_type=%s', ('KeyError',)),  # no event
        ('event=batch_cleanup outcome=retry', ()),  # no exception type
        ('event=batch_cleanup exception_type=%s', ('google.api_core.exceptions.Aborted',)),  # not an identifier
        ('event=batch_cleanup exception_type=%s', ('x' * 65,)),  # too long
        ('preevent=batch_cleanup exception_type=%s', ('KeyError',)),  # event= inside another key
    ],
)
def test_parse_refuses_unbounded_or_unlabelled_lines(msg, args):
    assert ee.parse(msg, lambda: msg % args) is None


def test_parse_reads_literal_event_and_formatted_type():
    msg = 'event=batch_projection_phase phase=%s outcome=error exception_type=%s'
    assert ee.parse(msg, lambda: msg % ('commit', 'ProjectionReplay')) == ('batch_projection_phase', 'ProjectionReplay')


def test_parse_skips_formatting_unless_the_template_qualifies():
    def explode():
        raise AssertionError('formatted a record that cannot match')

    assert ee.parse('plain warning %s', explode) is None
    assert ee.parse({'event': 'x'}, explode) is None


def test_pair_cap_folds_new_pairs_into_other(monkeypatch):
    monkeypatch.setattr(ee, 'MAX_PAIRS', 2)
    ee.record('a', 'E1')
    ee.record('b', 'E1')
    before_other = _value(ee.OVERFLOW_LABEL, ee.OVERFLOW_LABEL)
    before_a = _value('a', 'E1')
    ee.record('c', 'E1')
    ee.record('a', 'E1')
    assert _value(ee.OVERFLOW_LABEL, ee.OVERFLOW_LABEL) == before_other + 1
    assert _value('a', 'E1') == before_a + 1
    assert ee._pairs == {('a', 'E1'), ('b', 'E1')}


def test_a_broken_record_never_breaks_logging(installed):
    # Wrong arity: getMessage raises inside the hook, which swallows it; the record is still returned
    # for logging's own handler error path.
    factory = logging.getLogRecordFactory()
    record = factory('n', logging.ERROR, __file__, 1, 'event=batch_cleanup exception_type=%s %s', ('KeyError',), None)
    assert isinstance(record, logging.LogRecord)
    ee.observe(record)


def test_install_is_idempotent_and_chains_the_previous_factory(installed):
    seen = []
    base = logging.getLogRecordFactory()

    def outer(*args, **kwargs):
        seen.append(args[0])
        return base(*args, **kwargs)

    logging.setLogRecordFactory(outer)
    ee.install()
    wrapped = logging.getLogRecordFactory()
    ee.install()
    assert logging.getLogRecordFactory() is wrapped
    before = _value('batch_cleanup', 'KeyError')
    logging.getLogger('test.exception_events.chain').error('event=batch_cleanup exception_type=%s', 'KeyError')
    assert seen == ['test.exception_events.chain']
    # Two hooks in the chain still count the record once.
    assert _value('batch_cleanup', 'KeyError') == before + 1


def test_utils_metrics_installs_the_hook():
    import utils.metrics  # noqa: F401

    assert ee._installed_factory is not None
    record = logging.getLogRecordFactory()('n', logging.ERROR, __file__, 1, 'm', (), None)
    assert isinstance(record, logging.LogRecord)


def test_overflow_diverted_children_exist_from_import():
    from utils.batch_pipeline import vendor_route_metrics as metrics

    from utils.batch_pipeline import vendor_route_contracts as contracts

    # Declared by literal name so the alert emission gate sees it; it must stay the frozen contract name.
    assert metrics.OVERFLOW_DIVERTED._name + '_total' == contracts.METRIC_OVERFLOW_DIVERTED
    assert ee.EXCEPTION_EVENTS._name + '_total' == ee.METRIC_NAME
    keys = set(metrics.OVERFLOW_DIVERTED._metrics)
    assert {(p, q) for p in ('modulate', 'soniox') for q in ('fresh', 'recent', 'deep')} <= keys


@pytest.mark.parametrize('profile', ['deploy/cloud_run_gmp_sync.yaml', 'deploy/cloud_run_gmp_backend_sync.yaml'])
def test_sync_scrape_profiles_keep_the_counter(profile):
    import re
    from pathlib import Path

    import yaml

    config = yaml.safe_load((Path(__file__).resolve().parents[2] / profile).read_text())
    rules = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
    keep = next(rule for rule in rules if rule['action'] == 'keep')
    assert re.fullmatch(keep['regex'], ee.METRIC_NAME)
    for rule in rules:
        if rule['action'] == 'drop' and rule['sourceLabels'] == ['__name__']:
            assert not re.fullmatch(rule['regex'], ee.METRIC_NAME)
