"""PR-only paths moved from the individual nightly contract workflows."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci-tier"))
from backend_unit_scope import covers  # noqa: E402

PATHS = {
    "openapi": [
        "backend/**",
        "docs/api-reference/openapi.json",
        "docs/api-reference/app-client-openapi.json",
        "docs/api-reference/integration-public-openapi.json",
        "app/lib/backend/http/api/**",
        "app/lib/backend/schema/**",
        "app/lib/backend/schema/gen/**",
        "app/lib/models/announcement.dart",
        "app/lib/models/subscription.dart",
        "app/lib/models/user_usage.dart",
        "desktop/windows/src/renderer/src/lib/omiApi.generated.ts",
        "web/app/src/lib/omiApi.generated.ts",
        "web/admin/lib/services/omi-api/omiApi.generated.ts",
        "web/personas-open-source/src/lib/omiApi.generated.ts",
        "docs/docs.json",
        ".github/workflows/openapi-contract.yml",
        ".github/workflows/repo-checks.yml",
        ".github/actions/detect-changes/pr_contract_scope.py"
    ],
    "runtime": [
        "backend/**",
        "plugins/**",
        "Makefile",
        ".github/workflows/runtime_image_contracts.yml",
        ".github/workflows/desktop_backend_auto_dev.yml",
        ".github/workflows/gcp_*.yml",
        ".github/workflows/repo-checks.yml",
        ".github/actions/detect-changes/pr_contract_scope.py"
    ],
    "desktop": [
        ".github/workflows/desktop-backend-contracts.yml",
        "backend/testing/contracts/**",
        "backend/database/conversations.py",
        "backend/database/helpers.py",
        "backend/database/memories.py",
        "backend/models/**",
        "backend/test.sh",
        "backend/utils/encryption.py",
        "contract_tests/**",
        "desktop/macos/scripts/desktop-core-harness.sh",
        "desktop/macos/scripts/desktop-flow-lint.py",
        "desktop/macos/scripts/desktop_flow_contract.py",
        "desktop/macos/e2e/**",
        "desktop/macos/Desktop/Sources/DesktopAutomationBridge.swift",
        "desktop/macos/Desktop/Sources/DesktopAutomationOpenOmiShortcutQA.swift",
        "desktop/macos/Desktop/Sources/FloatingControlBar/RealtimeHubController.swift",
        "desktop/macos/Desktop/Sources/MainWindow/Pages/TasksPage.swift",
        "desktop/macos/Desktop/Sources/MainWindow/Pages/MemoriesPage.swift",
        "desktop/macos/Desktop/Sources/Rewind/Core/RewindArtifactGauntlet.swift",
        "backend/config/*.py",
        "backend/config/policy/**",
        "backend/database/*.py",
        "backend/database/cells/**",
        "backend/database/directory/**",
        "backend/database/jobstore/**",
        "backend/database/ports/**",
        "backend/omi_logging.py",
        "backend/routers/*.py",
        "backend/routers/listen/**",
        "backend/scripts/__init__.py",
        "backend/scripts/dart_model_groups.py",
        "backend/scripts/dart_schema_groups.py",
        "backend/scripts/generate_dart_models.py",
        "backend/scripts/generate_swift_openapi_types.py",
        "backend/scripts/generate_ts_openapi_types.py",
        "backend/services/*.py",
        "backend/testing/parity_pack_v0/**",
        "backend/utils/*.py",
        "backend/utils/account_cutover/**",
        "backend/utils/agent_capabilities/**",
        "backend/utils/batch_pipeline/**",
        "backend/utils/capture/**",
        "backend/utils/conversations/**",
        "backend/utils/enrichment/**",
        "backend/utils/home_feed/**",
        "backend/utils/llm/**",
        "backend/utils/llms/**",
        "backend/utils/mcp_server/**",
        "backend/utils/media/**",
        "backend/utils/memory/**",
        "backend/utils/messaging/**",
        "backend/utils/observability/**",
        "backend/utils/open_loops/**",
        "backend/utils/other/**",
        "backend/utils/retrieval/**",
        "backend/utils/rollout/**",
        "backend/utils/speaker_tag_prompts/**",
        "backend/utils/speakers/**",
        "backend/utils/stt/**",
        "backend/utils/sync/**",
        "backend/utils/task_intelligence/**",
        ".github/workflows/repo-checks.yml",
        ".github/actions/detect-changes/pr_contract_scope.py"
    ]
}


def selected(files):
    return {name for name, patterns in PATHS.items() if covers(patterns, files)}


if __name__ == "__main__":
    for name in sorted(selected(sys.stdin.read().splitlines())):
        print(f"{name}=true")
