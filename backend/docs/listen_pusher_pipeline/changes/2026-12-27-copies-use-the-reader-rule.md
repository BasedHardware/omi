# Mail, app deliveries, personas and recaps use the reader rule

What is made from a conversation asks the same rule as the page of that conversation
(`read_card` and `visible_cards` in `utils/conversations/media_disclosure.py`):

- The mail with a summary carries what the shared page shows. It is read again just before it is sent. With no
  title and no summary left it is a 404.
- The delivery of a new conversation to apps (`utils/conversations/v3/created.py`) carries what an app can read
  with its key. A conversation that an app cannot read is not sent and no longer owed. A check that fails is
  retried like a send that failed.
- A persona is built from what an app could read, in the daily refresh too.
- A recap is made from what its owner is shown (`recap_window.as_shown`): the evening recap, a missed day, a recap
  that is made again and the test in the settings.

A check that cannot be read stops all four, and a request answers 503. It costs the reads of the page: about two
small documents for each recording.

Tests: `tests/unit/test_share_email_reader_rule.py`, `test_app_copies_reader_rule.py` and `test_recap_reader_rule.py`.
