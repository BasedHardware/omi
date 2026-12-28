# Mail, app deliveries, webhooks, personas and recaps use the reader rule

What is made from a conversation asks the same rule as the page of that conversation
(`read_card` and `visible_cards` in `utils/conversations/media_disclosure.py`):

- The mail with a summary carries what the shared page shows. It is read again just before it is sent. With no
  title and no summary left it is a 404, and a conversation made private meanwhile is a 409.
- A conversation that is sent to an app or to the developer webhook is read again right before each send, each
  retry and before it is put in the queue of failed sends (`utils/conversations/outgoing.py`). It carries what an
  app can read with its key at that moment. One that no app can read is not sent, nor one that was discarded, hidden,
  made private or put under repair while the send waited. A read that fails, or a stored field that cannot be decoded,
  is tried again like a send that failed. After the last try the queue keeps the id of the conversation. A send to
  an app that nobody repeats (Finish on request, a conversation made by an integration) reads up to three times.
- A persona is built from what an app could read, in the daily refresh too. The refresh reads the conversations once
  for all personas of an account and before it generates anything. One that could not read them does not count as
  today's.
- A recap is made from what an app could read (`utils/conversations/recap_cards.py`), because it can be shared and
  is sent to the webhook: the evening recap, a missed day, a recap that is made again and the test in the settings.
  It lists the tasks of conversations that are shown whole.
- The shared page, and all that shows a stranger one conversation, asks about the conversations that were merged
  into it as the lists for apps do. It follows 16 merges in a row and asks about 500 conversations at most.

A check that cannot be read stops each of these, and a request answers 503. It costs the reads of the page: about two
small documents for each recording, and the conversation itself before each send.

Tests: `tests/unit/test_share_email_reader_rule.py`, `test_app_copies_reader_rule.py`, `test_outgoing_conversation.py`,
`test_recap_reader_rule.py` and `test_integration_deleted_pieces.py`.
