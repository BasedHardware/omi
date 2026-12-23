"""Guard Swift log arguments, including multiline NSLog format arguments."""

import re
import unittest
from pathlib import Path

SOURCES = Path(__file__).resolve().parents[2] / "Desktop/Sources"


class LogPrivacyTests(unittest.TestCase):
    def test_profile_and_assistant_logs_omit_personal_text(self):
        assistants = "ProactiveAssistants/Assistants"
        identity = (
            r"(?:,\s*|\\\()(?:self\.|authResult\.)?"
            r"(?:savedEmail|email|selectedUser|user\.uid|tokens\.localId|(?:expectedUser|user|tokenUser)Id|"
            r"given|family|givenName|familyName|trimmedName|(?:extracted|new)(?:GivenName|FamilyName|Email))\b"
        )
        for file, forbidden in (
            ("AuthService.swift", identity),
            (f"{assistants}/MemoryExtraction/MemoryAssistant.swift", r"memory\.content\b"),
            (f"{assistants}/Goals/GoalsAIService.swift", r"\\\(prompt\)"),
        ):
            source = (SOURCES / file).read_text()
            calls = re.findall(r"(?ms)^ *(?:NSLog|log|logError)\((.*?)\) *$", source)
            self.assertTrue(calls, file)
            for call in calls:
                with self.subTest(file=file, call=call):
                    self.assertNotRegex(call, forbidden)
