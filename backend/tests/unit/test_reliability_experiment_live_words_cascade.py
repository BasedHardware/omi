"""Released Finish bodies can carry display text. Only stored speech is authoritative."""

import pytest

from models.conversation import ProcessConversationRequest


@pytest.mark.parametrize('tail', [None, 'malformed', {'v': 1, 'lines': [[['draft', 1, 2]]]}])
@pytest.mark.parametrize('window', [{}, {'live_conversation_id': 'window'}])
def test_legacy_display_words_do_not_become_processing_input(tail, window):
    request = ProcessConversationRequest.model_validate({**window, 'live_tail': tail})
    assert request.finish_only_body
    assert not request.empty_body
    assert request.model_dump(exclude_unset=True) == window


def test_other_fields_still_disqualify_finish_only():
    request = ProcessConversationRequest.model_validate({'live_tail': {}, 'extra': True})
    assert not request.finish_only_body
