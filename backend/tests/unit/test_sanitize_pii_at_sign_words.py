"""sanitize_pii() must mask words that contain '@' but are not matched as emails.

Bug: ``utils/log_sanitizer.py`` ``sanitize_pii`` masked emails with ``_EMAIL_PATTERN``
and then skipped *every* word containing ``'@'`` on the assumption that it was an
already-masked email. A word with '@' that the email pattern does not match was
therefore logged verbatim, even though ``sanitize_pii`` promises to always mask:

- an ``@handle`` in user text,
- an email with a non-ASCII local part (``josé@example.com``),
- an ordinary email cut by the 200-char truncation (``...john.doe@gm``), whose
  local part then leaks in full.

Reachable from ``utils/chat_turn.py`` (``logger.info(f'send_message {sanitize_pii(data.text)} ...')``),
which logs every chat message, and from ``routers/mcp.py`` search-query logging and
``utils/retrieval/tools/calendar_tools.py`` attendee logging.

Fix: only a word the email pattern actually matched keeps its (masked) form; any
other word is length-masked like the rest of the text.
"""

from utils.log_sanitizer import sanitize_pii


def test_at_handle_in_user_text_is_masked():
    result = sanitize_pii("ask @johnsmith about it")
    assert "johnsmith" not in result
    assert result == "*** @j***th a***t ***"


def test_non_ascii_local_part_email_is_masked():
    result = sanitize_pii("josé@example.com")
    assert "josé" not in result


def test_email_cut_by_truncation_does_not_leak_local_part():
    text = "x" * 180 + " write to john.doe@gmail.com please"
    assert len(text) > 200
    result = sanitize_pii(text)
    # Truncation leaves "john.doe@gm", which the email pattern cannot match.
    assert "john.doe" not in result
    assert result.endswith("...")


def test_matched_emails_keep_existing_masked_form():
    assert sanitize_pii("John Doe john@example.com") == "*** *** j***n@example.com"
    assert sanitize_pii("<john.doe@gmail.com>,") == "<j***e@gmail.com>,"
    assert sanitize_pii("a@example.com") == "***@example.com"
