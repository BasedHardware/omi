from pathlib import Path
import re

from database.batch_account_authority_schema import USER_POLICY_FIELDS
from database.batch_privacy_attempt import CONVERSATION_AUTHORITY_FIELDS, SCHEMA_FIELD, TOKEN_FIELD, TOKEN_SCHEMA
from database.batch_privacy_write_fence import _ROOT_AUTHORITIES


def test_workerd_privacy_token_contract_matches_python():
    root = Path(__file__).resolve().parents[3]
    source = (root / 'backend-go/internal/platform/docstore/privacy_token.go').read_text(encoding='utf-8')

    for declaration, expected in (
        ('privacyConversationFields', CONVERSATION_AUTHORITY_FIELDS),
        ('privacyUserFields', USER_POLICY_FIELDS),
        ('privacyRootAuthorities', _ROOT_AUTHORITIES),
    ):
        fields = re.search(rf'var {declaration} = \[\]string\{{([^}}]*)\}}', source)
        assert fields, declaration
        assert set(re.findall(r'"([^"]+)"', fields.group(1))) == expected

    assert re.search(rf'"{re.escape(TOKEN_FIELD)}"\s*:', source)
    assert re.search(rf'"{re.escape(SCHEMA_FIELD)}"\s*:\s*{TOKEN_SCHEMA}\s*\}}', source)
