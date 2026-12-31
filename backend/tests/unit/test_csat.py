from database import csat as csat_db


def test_normalize_config_clamps_stored_doc(monkeypatch):
    normalized = csat_db.normalize_config(
        {
            'enabled': False,
            'title': '  ',
            'question_threshold': 500,
            'comment_max_score': 9,
            'revision': -3,
        }
    )
    assert normalized['enabled'] is False
    # Blank copy falls back to the default, never an empty bar.
    assert normalized['title'] == csat_db.DEFAULT_TITLE
    assert normalized['question_threshold'] == 50
    assert normalized['comment_max_score'] == 5
    assert normalized['revision'] == 0
