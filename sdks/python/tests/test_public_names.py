import subprocess
import sys

import pytest

CALL = """
import asyncio
try:
    asyncio.run({name}(asyncio.Queue()))
except ValueError as error:
    assert str(error) == "Deepgram api_key is required"
else:
    raise AssertionError("no error")
"""


@pytest.mark.parametrize(
    "imports,name",
    [
        ("import omi", "omi.transcribe"),
        ("import omi; omi.transcribe", "omi.transcribe"),
        ("from omi import transcribe; from omi import transcribe", "transcribe"),
        ("from omi.transcribe import transcribe; import omi", "omi.transcribe"),
        ("from omi import transcribe; import omi.transcribe", "omi.transcribe.transcribe"),
    ],
)
def test_transcribe_can_be_called_after_any_import(imports, name):
    result = subprocess.run([sys.executable, "-c", imports + CALL.format(name=name)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
