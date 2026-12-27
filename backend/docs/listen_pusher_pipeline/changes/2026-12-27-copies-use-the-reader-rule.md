# Mail, app deliveries, webhooks, personas and recaps use the reader rule

What is made from a conversation asks the same rule as the page of that conversation
(`read_card` and `visible_cards` in `utils/conversations/media_disclosure.py`):

- The mail with a summary carries what the shared page shows. It is read again just before it is sent. With no
  title and no summary left it is a 404, and a conversation made private meanwhile is a 409.
- A conversation that is sent to an app or to the developer webhook is read again right before each send, each
  retry and before it is put in the queue of failed sends (`utils/conversations/outgoing.py`). It carries what an
  app can read with its key at that moment. One that no app can read is not sent. When the check fails, a delivery to
  an app is owed like a send that failed; the webhook is not sent, as before.
- A persona is built from what an app could read, in the daily refresh too. A refresh that could not read the
  conversations does not count as today's.
- A recap is made from what an app could read (`utils/conversations/recap_cards.py`), because it can be shared and
  is sent to the webhook: the evening recap, a missed day, a recap that is made again and the test in the settings.
  It lists the tasks of conversations that are shown whole.
- The shared page, and all that shows a stranger one conversation, asks about the conversations that were merged
  into it as the lists for apps do.

A check that cannot be read stops each of these, and a request answers 503. It costs the reads of the page: about two
small documents for each recording, and the conversation itself before each send.

Tests: `tests/unit/test_share_email_reader_rule.py`, `test_app_copies_reader_rule.py`, `test_outgoing_conversation.py`,
`test_recap_reader_rule.py` and `test_integration_deleted_pieces.py`.
