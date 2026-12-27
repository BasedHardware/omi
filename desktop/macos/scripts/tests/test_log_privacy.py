"""Check the data in diagnostic arguments in selected Swift and ACP methods."""

import re
import unittest
from pathlib import Path

MAC = Path(__file__).resolve().parents[2]
SOURCES = MAC / "Desktop/Sources"


class LogPrivacyTests(unittest.TestCase):
    def check_methods(self, file, methods, fields=(), arguments=()):
        source = (SOURCES / file).read_text()
        for name in methods.split():
            with self.subTest(file=file, method=name):
                # These methods and their closing braces are indented two spaces.
                body = re.search(rf"(?ms)^  (?:\w+ )*func {name}\(.*?^  \}} *$", source)
                self.assertIsNotNone(body)
                calls = re.findall(r"(?ms)^ *(?:NSLog|log|logError|print)\((.*?)\) *$", body[0])
                self.assertTrue(calls)
                for call in calls:
                    # Remove only complete approved interpolations. The rest must be
                    # a literal, optionally followed by an approved format argument.
                    value = " ".join(call.split())
                    for field in fields:
                        value = value.replace("\\(" + field + ")", "")
                    self.assertNotIn("\\(", value, call)
                    literal = re.fullmatch(r'"[^"]*"(?:, (.*))?', value)
                    self.assertIsNotNone(literal, call)
                    if literal[1] is not None:
                        self.assertIn(literal[1], arguments, call)

    def test_sign_in_skips_unused_conversation_read(self):
        source = (SOURCES / "AuthService.swift").read_text()
        reads = re.findall(r"\.getConversations\s*\(", source)
        self.assertEqual(len(reads), 0)

    def test_auth(self):
        failure = "Self.authFailureForLog(status: httpResponse.statusCode, data: data)"
        self.check_methods(
            "AuthService.swift",
            "signInWithPasswordViaAuthEmulator exchangeCodeForToken exchangeCustomTokenForIdToken "
            "signInWithAppleIdentityToken refreshIdToken",
            fields=[failure],
            arguments=[failure, "Self.firebaseParseFailureSummary(data)", "httpResponse.statusCode"],
        )
        self.check_methods(
            "AuthService.swift",
            "bootstrapLocalHarnessAuthIfNeeded commitSignedInSession restoreAuthState setupAuthStateListener "
            "signInWithAppleNative signIn updateGivenName updateGivenNameOwnerBound loadNameFromBackendIfNeeded "
            "saveTokens getIdToken",
            fields=["String(describing: self.sessionCoordinator.phase)", "savedSignedIn", "self.isSignedIn",
                    "provider", "nsError.domain", "nsError.code"],
            arguments=['savedSignedIn ? "true" : "false"', "expiryTime.description", "provider", "error: error",
                       "error.localizedDescription", "firebaseError.localizedDescription"],
        )

    def test_content(self):
        for page in ("Conversations", "Memories", "Tasks"):
            self.check_methods(f"MainWindow/Pages/{page}Page.swift", "performSearch",
                               ["result.count", "results.count"], ["error: error"])
        self.check_methods("Chat/AgentRuntimeProcess.swift", "processStdoutData", ["generation", "processGeneration"])
        self.check_methods("ProactiveAssistants/Services/NotificationService.swift", "deliverNotification",
                           ["assistantId", "errorDescription"])
        self.check_methods(
            "AppState/AppState+ListenEvents.swift", "handleBackendSegments appendNewTranscriptSegment",
            ["speakerId", "newSegment.speaker", "totalSegmentCount", "speakerSegments.count",
             *(f'String(format: "%.1f", {segment}.{time})'
               for segment in ("segment", "newSegment") for time in ("start", "end"))],
        )
        self.check_methods(
            "ProactiveAssistants/Assistants/MemoryExtraction/MemoryAssistant.swift", "handleResultWithScreenshot",
            ["confidencePercent", "Int(threshold * 100)", "memory.category.rawValue"],
        )
        self.check_methods(
            "ProactiveAssistants/Assistants/Goals/GoalsAIService.swift",
            "createSuggestedGoal extractProgressOfEachGoal extractProgress",
            ["goal.id", "taskId", "confirmedIds.count", "goals.count", "type(of: error)", "error.localizedDescription",
             "suggestion.linkedTaskIds?.count ?? 0", "ctx.memories.count", "ctx.conversations.count",
             "ctx.actionItems.count", "ctx.persona.count", "ctx.existingGoals.count", "ctx.completedGoals.count",
             "ctx.abandonedGoals.count"],
        )

    def test_acp(self):
        source = (MAC / "agent/src/adapters/acp.ts").read_text()
        for name in ("handleLine", "translateSessionUpdate"):
            body = re.search(rf"(?ms)^  private {name}\(.*?^  \}} *$", source)
            self.assertIsNotNone(body)
            calls = re.findall(r"this\.log\((.*?)\);", body[0], re.S)
            self.assertTrue(calls)
            for call in calls:
                self.assertRegex(call, r"^`(?:[^`$]|\$\{(?:this\.adapterId|sessionUpdate)\})*`$")


if __name__ == "__main__":
    unittest.main()
