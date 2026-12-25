"""Background memory context is optional for a recap. Day statistics still matter."""

import pytest

from tests.unit.test_daily_summary_zero_coordinate_locations import _Convo, _configure, ext
from utils.memory.read_resilience import MemoryReadAdmissionDenied


@pytest.mark.parametrize(
    ('error', 'reason'),
    [(MemoryReadAdmissionDenied(), 'capacity_full'), (RuntimeError('store failed'), 'unavailable'), (None, None)],
)
def test_recap_with_or_without_background_memories(ext, error, reason):
    _configure(ext)
    # Deep recaps render background context directly in the model prompt.
    ext.users_db.get_user_profile.return_value['daily_summary_depth'] = 'deep'
    ext.get_prompt_memories.return_value = ('Casey', 'Enjoys sailing.')
    ext.get_prompt_memories.side_effect = error
    ext.memories_db.count_memories_created.return_value = 4
    ext.get_llm.return_value.invoke.return_value.content = '{"overview": "The team settled on a date."}'
    learned = [{'memory_id': 'm1', 'content': 'Launch is on Monday.'}]

    recap = ext.generate_comprehensive_daily_summary('uid', [_Convo('c1')], '2026-12-24', memories_learned=learned)

    ext.get_prompt_memories.assert_called_once_with('uid')
    assert recap['overview'] == 'The team settled on a date.'
    assert recap['stats']['memories_created'] == 4
    assert recap['memories_learned'] == learned
    ext.screen_activity_db.get_screen_activity.assert_called_once()
    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    if error is None:
        assert 'Casey. Enjoys sailing.' in prompt
        ext.record_fallback.assert_not_called()
    else:
        assert 'The User' in prompt
        assert 'Enjoys sailing.' not in prompt
        ext.record_fallback.assert_called_once_with(
            component='daily_summary',
            from_mode='background_memories',
            to_mode='without_background_memories',
            reason=reason,
            outcome='degraded',
            log=ext.logger,
        )


def test_admission_denial_still_reaches_daily_synthesis(ext, monkeypatch):
    _configure(ext)
    ext.get_prompt_memories.side_effect = MemoryReadAdmissionDenied()

    def synthesize(uid, conversations, **kwargs):
        assert kwargs['owner_name'] == 'The User'
        return {'overview': 'The team shipped.'}

    monkeypatch.setattr(ext.daily_synthesis, 'summary_fields', synthesize)
    recap = ext.generate_comprehensive_daily_summary('uid', [_Convo('c1')], '2026-12-24')

    assert recap['overview'] == 'The team shipped.'
    ext.record_fallback.assert_called_once()


def test_later_read_failure_still_reaches_job_retry(ext):
    _configure(ext)
    ext.get_prompt_memories.side_effect = MemoryReadAdmissionDenied()
    ext.memories_db.count_memories_created.side_effect = RuntimeError('count failed')

    with pytest.raises(RuntimeError, match='count failed'):
        ext.generate_comprehensive_daily_summary('uid', [_Convo('c1')], '2026-12-24')
