#!/usr/bin/env python3
"""Contract fixtures, including verbatim historical bad code verified with --verify-history."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_web_contracts import HEADER_BASELINE, ROOT, check_source, scan

# The real baseline is empty now; these fixtures bring their own entry.
BASELINE_PATH = "web/admin/app/(protected)/dashboard/example/page.tsx"
with_baseline = patch.dict(HEADER_BASELINE, {BASELINE_PATH: 4})

# Verbatim excerpts. Verification is explicit so shallow CI needs no network/history fetch.
HISTORICAL = [
    (
        "03447bad6986d48bb7839e4086c436fa34db9683",
        "web/app/src/hooks/useActionItems.ts",
        "    try {\n      await toggleActionItemCompleted(id, completed);\n    } catch (err) {\n      console.error('Failed to toggle completion:', err);\n      // Revert on error\n      setItems((prev) =>\n        prev.map((item) =>\n          item.id === id ? { ...item, completed: !completed, completed_at: null } : item,\n        ),\n      );\n      setError(err instanceof Error ? err.message : 'Failed to update task');\n    }\n",
    ),
    (
        "20bc2e320f9b3f0ac8ed8ea3615ac9c7be269c1a",
        "web/app/src/hooks/useActionItems.ts",
        "      try {\n        await Promise.all(ids.map((id) => deleteActionItem(id)));\n      } catch (err) {\n        console.error('Failed to bulk delete:', err);\n        // Revert on error\n        setItems((prev) => [...prev, ...deletedItems]);\n        setError(err instanceof Error ? err.message : 'Failed to delete tasks');\n      }\n    },\n",
    ),
    (
        "3762d0c830af1e239fec790639c062f6e5135dd0",
        "web/app/src/components/notifications/NotificationCenter.tsx",
        "  const now = new Date();\n  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());\n  const yesterday = new Date(today.getTime() - 24 * 60 * 60 * 1000);\n\n",
    ),
]


class WebContractsTests(unittest.TestCase):
    def rules(self, path, source):
        return {e.split(": ")[1] for e in check_source(path, source)}

    def test_retired_routes(self):
        for route in ("chat", "recaps", "my-apps", "persona"):
            with self.subTest(route=route):
                self.assertIn(
                    "A", self.rules(f"web/app/src/app/(group)/{route}/page.tsx", "")
                )
                for snippet in (
                    f"{{ source: '/{route}', destination: '/home' }}",
                    f"redirect('/{route}')",
                    f"{{ '/{route}': home }}",
                    f"if (request.pathname === '/{route}') redirect('/home')",
                ):
                    self.assertIn("A", self.rules("web/app/next.config.ts", snippet))
        self.assertEqual(set(), self.rules("web/app/src/components/chat/Card.tsx", ""))
        self.assertEqual(set(), self.rules("web/app/src/app/home/page.tsx", ""))
        self.assertEqual(
            set(),
            self.rules(
                "web/app/src/hooks/useNotifications.ts",
                "if (navigateTo.startsWith('/chat/')) return '/home';",
            ),
        )

    def test_moonshine_imports(self):
        for snippet in (
            "import { useState } from '@tschk/moonshine-react';",
            "import '@tschk/moonshine-react';",
            "const x = import('@tschk/moonshine-react');",
            "require('@tschk/moonshine-react')",
        ):
            self.assertIn("B", self.rules("web/app/src/x.ts", snippet))
            self.assertEqual(
                set(), self.rules("web/app/scripts/copy-moonshine-assets.ts", snippet)
            )
        self.assertEqual(
            set(),
            self.rules(
                "web/app/src/x.ts", "import { signal } from '@tschk/moonshine';"
            ),
        )
        self.assertEqual(
            set(), self.rules("web/app/src/x.ts", "// import '@tschk/moonshine-react';")
        )

    def test_admin_boundaries(self):
        for snippet in (
            "user.getIdToken()",
            "import { doc } from 'firebase/firestore';",
            "fetch('/api', {headers: {'Authorization': token}})",
        ):
            self.assertIn("C", self.rules("web/admin/components/example.tsx", snippet))
            for allowed in (
                "hooks/useAuthToken.ts",
                "lib/firebase/client.ts",
                "components/auth-provider.tsx",
                "app/login/page.tsx",
                "hooks/__tests__/x.ts",
                "hooks/x.test.ts",
            ):
                self.assertEqual(set(), self.rules("web/admin/" + allowed, snippet))
        self.assertEqual(
            set(), self.rules("web/admin/components/example.tsx", "authFetch(url)")
        )
        # Server header exceptions must not exempt getIdToken/Firestore or client code.
        self.assertEqual(
            set(), self.rules("web/admin/lib/posthog.ts", "{Authorization: key}")
        )
        self.assertIn("C", self.rules("web/admin/lib/posthog.ts", "user.getIdToken()"))
        self.assertIn(
            "C",
            self.rules(
                "web/admin/lib/posthog.ts", '"use client"; {Authorization: key}'
            ),
        )
        self.assertIn(
            "C", self.rules("web/admin/lib/new-helper.ts", "{Authorization: key}")
        )

    @with_baseline
    def test_header_baseline_must_match_and_shrink(self):
        path = BASELINE_PATH
        for count in (0, 3, 4, 5):
            self.assertEqual(
                count != 4, "C" in self.rules(path, "{Authorization: token};" * count)
            )
        self.assertIn(
            "C", self.rules(path, "{Authorization: token};" * 4 + "user.getIdToken()")
        )

    def test_completion_rollback(self):
        bad = "try { await save(); } catch (err) { setItems(p => p.map(i => ({...i, completed: !completed, completed_at: null}))); }"
        self.assertIn("D", self.rules("web/app/src/hooks/nested/useTasks.ts", bad))
        for good in (
            bad.replace("!completed", "previous.completed"),
            bad.replace("completed_at: null", "completed_at: previous.completed_at"),
            bad.replace("catch (err)", "finally"),
        ):
            self.assertEqual(set(), self.rules("web/app/src/hooks/useTasks.ts", good))
        self.assertEqual(set(), self.rules("web/app/src/lib/tasks.ts", bad))

    def test_bulk_delete_rollback(self):
        bad = "try { await Promise.all(tasks); } catch { setItems(prev => [...prev, ...deletedItems]); }"
        for name in ("prev", "rows"):
            self.assertIn("D", self.rules("web/app/src/hooks/useTasks.ts", bad.replace("prev", name)))
        for good in (
            bad.replace("Promise.all(tasks)", "save()"),
            bad.replace("...deletedItems", "failedItem"),
            "try { Promise.all(tasks); } catch {} try { save(); } catch { setItems(prev => [...prev, ...deletedItems]); }",
        ):
            self.assertEqual(set(), self.rules("web/app/src/hooks/useTasks.ts", good))

    def test_bulk_delete_restores_only_failed_items(self):
        path = "web/app/src/hooks/useTasks.ts"
        batch = """
            try {
                await Promise.all(items.map(async item => {
                    try { await remove(item) } catch { failed.push(item) }
                }))
                if (failed.length) throw Error()
            } catch { setItems(prev => [...prev, ...failed]) }
        """
        for parameter in ("prev", "rows"):
            with self.subTest(parameter=parameter, restore="partial"):
                self.assertEqual(set(), self.rules(path, batch.replace("prev", parameter)))
            with self.subTest(parameter=parameter, restore="full"):
                full = batch.replace("prev", parameter).replace("...failed", "...items")
                self.assertIn("D", self.rules(path, full))

    def test_day_arithmetic(self):
        for root in ("web/app/src", "web/frontend/src"):
            for duration in ("24 * 60 * 60 * 1000", "86_400_000", "86400000"):
                self.assertIn(
                    "E", self.rules(root + "/date.ts", "today.getTime() - " + duration)
                )
                self.assertEqual(
                    set(),
                    self.rules(root + "/date.ts", "today.getTime() / " + duration),
                )
            self.assertEqual(
                set(), self.rules(root + "/date.ts", "new Date(y, m, d - 1)")
            )
        self.assertEqual(
            set(), self.rules("web/admin/lib/date.ts", "today.getTime() - 86400000")
        )

    def test_comments_and_strings_are_not_code(self):
        source = "// today.getTime() - 86400000\n/* user.getIdToken() */\nconst text = 'getTime() - 86400000';"
        self.assertEqual(set(), self.rules("web/app/src/hooks/x.ts", source))
        self.assertEqual(set(), self.rules("web/admin/components/x.tsx", source))

    def test_historical_regressions(self):
        for sha, path, snippet in HISTORICAL:
            with self.subTest(commit=sha):
                self.assertIn(
                    "E" if "NotificationCenter" in path else "D",
                    self.rules(path, snippet),
                )

    @with_baseline
    def test_scan_empty_retired_directory_and_missing_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for directory in ("web/app/src/app/chat", "web/admin", "web/frontend/src"):
                (root / directory).mkdir(parents=True)
            errors = scan(root)
            self.assertTrue(any(": A:" in e for e in errors))
            self.assertTrue(any("remove its raw-header baseline" in e for e in errors))
            ignored = root / "web/admin/node_modules/bad.ts"
            ignored.parent.mkdir()
            ignored.write_text("user.getIdToken()")
            self.assertEqual(errors, scan(root))


def verify_history():
    for sha, path, snippet in HISTORICAL:
        source = subprocess.check_output(
            ["git", "show", f"{sha}:{path}"], cwd=ROOT, text=True
        )
        assert snippet in source, f"{sha}: fixture drift"
        assert check_source(path, source), f"{sha}: historical regression missed"
        print(f"Historical bad snapshot FAIL (expected): {sha} {path}")
    for fix, path in (
        ("091eda3c867", "web/app/src/hooks/useActionItems.ts"),
        ("e6877adc9f0", "web/app/src/hooks/useActionItems.ts"),
        ("25d76429be7", "web/app/src/components/notifications/NotificationCenter.tsx"),
    ):
        bad = subprocess.check_output(
            ["git", "show", f"{fix}^1:{path}"], cwd=ROOT, text=True
        )
        assert check_source(path, bad), f"{fix}^1: regression missed"
        current = subprocess.check_output(
            ["git", "show", f"origin/main:{path}"], cwd=ROOT, text=True
        )
        assert not check_source(path, current), f"{path}: main fails"
        print(f"Fix parent FAIL (expected): {fix}^1; origin/main PASS: {path}")


if __name__ == "__main__":
    if "--verify-history" in sys.argv:
        sys.argv.remove("--verify-history")
        verify_history()
    unittest.main()
