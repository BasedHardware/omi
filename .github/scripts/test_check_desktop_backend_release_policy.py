#!/usr/bin/env python3

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).with_name("check-desktop-backend-release-policy.py")
SPEC = importlib.util.spec_from_file_location("desktop_backend_release_policy", SCRIPT)
assert SPEC and SPEC.loader
POLICY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = POLICY
SPEC.loader.exec_module(POLICY)

LINEAGE_SCRIPT = Path(__file__).with_name("verify_desktop_backend_image_lineage.py")
LINEAGE_SPEC = importlib.util.spec_from_file_location("desktop_backend_image_lineage", LINEAGE_SCRIPT)
assert LINEAGE_SPEC and LINEAGE_SPEC.loader
LINEAGE = importlib.util.module_from_spec(LINEAGE_SPEC)
sys.modules[LINEAGE_SPEC.name] = LINEAGE
LINEAGE_SPEC.loader.exec_module(LINEAGE)

REPOSITORY = "gcr.io/based-hardware-dev/desktop-backend"
INDEX_DIGEST = "sha256:c0e01b33a33bb41d2dd5009a43353fb4ec43f18aeb8aac292c1751dceb081b57"
RUNTIME_DIGEST = "sha256:1bb2df293d5287e2af54ed14e1f923013a44d453546984e51157b71c7e25dc5e"


def _buildx_index(*, runtime_platform: dict[str, str] | None = None) -> dict[str, object]:
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": RUNTIME_DIGEST,
                "size": 1987,
                "platform": runtime_platform or {"architecture": "amd64", "os": "linux"},
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": f"sha256:{'2' * 64}",
                "size": 566,
                "annotations": {
                    "vnd.docker.reference.digest": RUNTIME_DIGEST,
                    "vnd.docker.reference.type": "attestation-manifest",
                },
                "platform": {"architecture": "unknown", "os": "unknown"},
            },
        ],
    }


class DesktopBackendReleasePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        workflows = ROOT / ".github" / "workflows"
        cls.dev = (workflows / "desktop_backend_auto_dev.yml").read_text(encoding="utf-8")
        cls.prod = (workflows / "desktop_backend_prod.yml").read_text(encoding="utf-8")
        cls.stable = (workflows / "desktop_promote_prod.yml").read_text(encoding="utf-8")
        cls.recovery = (workflows / "desktop_backend_recover_prod.yml").read_text(encoding="utf-8")
        cls.dockerfile = (ROOT / "backend/Dockerfile.desktop_backend").read_text(encoding="utf-8")
        cls.python_health = (ROOT / "backend/routers/desktop_core.py").read_text(encoding="utf-8")
        cls.python_chat = (ROOT / "backend/routers/desktop_chat.py").read_text(encoding="utf-8")

    def test_current_release_boundary_passes(self) -> None:
        self.assertEqual(
            POLICY.validate_all(
                dev=self.dev,
                prod=self.prod,
                stable=self.stable,
                recovery=self.recovery,
                dockerfile=self.dockerfile,
                python_health=self.python_health,
                python_chat=self.python_chat,
            ),
            [],
        )

    def test_development_workflow_covers_full_desktop_runtime_source_closure(self) -> None:
        self.assertIn("'backend/**/*.py'", self.dev)
        self.assertIn("'backend/pylock.runtime.toml'", self.dev)

    def test_requires_python_dockerfile_context_for_every_desktop_deploy(self) -> None:
        retired_desktop_context = "./desktop/macos/" + "Backend" + "-Rust"
        mutations = (
            ("context: .", f"context: {retired_desktop_context}", "context: ."),
            (
                "file: ./backend/Dockerfile.desktop_backend",
                f"file: {retired_desktop_context}/Dockerfile",
                "file: ./backend/Dockerfile.desktop_backend",
            ),
        )
        for workflow, production in ((self.dev, False), (self.prod, True)):
            for original, replacement, required in mutations:
                with self.subTest(production=production, replacement=replacement):
                    errors = POLICY.validate_deploy_workflow(
                        workflow.replace(original, replacement, 1),
                        production=production,
                    )
                    self.assertTrue(any(required in error for error in errors), errors)



    def test_rejects_sidecar_attach_without_rendered_expected_env_state(self) -> None:
        """#12098 made --expected-env-state required and updated only the backend caller.

        Every other fragment this policy required was still present, so both
        desktop deploy paths passed the check and then died at the attach step
        with an argparse usage error. Bind the requirement to the step.
        """
        for workflow, production in ((self.dev, False), (self.prod, True)):
            with self.subTest(production=production, mutation="drop --expected-env-state"):
                errors = POLICY.validate_deploy_workflow(
                    workflow.replace('            --expected-env-state=', '            --unused-arg=', 1),
                    production=production,
                )
                self.assertTrue(any("--expected-env-state" in error for error in errors), errors)

            with self.subTest(production=production, mutation="drop the render step"):
                errors = POLICY.validate_deploy_workflow(
                    workflow.replace("Render desktop backend expected env state", "Render something else"),
                    production=production,
                )
                self.assertTrue(any("Render desktop backend expected env state" in e for e in errors), errors)

            with self.subTest(production=production, mutation="render without --desktop-state-output"):
                errors = POLICY.validate_deploy_workflow(
                    workflow.replace('--desktop-state-output', '--state-output', 1),
                    production=production,
                )
                self.assertTrue(any("--desktop-state-output" in error for error in errors), errors)

    def test_rejects_traffic_before_candidate_proof(self) -> None:
        mutated = self.dev.replace(
            "      - name: Prove candidate chat compatibility",
            "      - name: Prove candidate chat compatibility moved\n"
            "        if: false\n"
            "        run: true\n\n"
            "      - name: Prove candidate chat compatibility",
            1,
        ).replace(
            "      - name: Route traffic to accepted desktop-backend revision",
            "      - name: Traffic promotion omitted",
            1,
        )
        errors = POLICY.validate_deploy_workflow(mutated, production=False)
        self.assertTrue(any("missing ordered release step" in error for error in errors), errors)

    def test_rejects_missing_or_bypassed_development_probe_signer(self) -> None:
        missing_signer = self.dev.replace(
            '--signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT" \\\n',
            "",
            1,
        )
        missing_mapping = self.dev.replace(
            "          FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}\n",
            "",
            1,
        )
        missing_empty_check = self.dev.replace(
            '          if [[ -z "${FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT:-}" ]]; then\n',
            "",
            1,
        )
        missing_gate = self.dev.replace(
            "      - name: Mint candidate probe identity", "      - name: Probe identity omitted", 1
        )

        signer_errors = POLICY.validate_deploy_workflow(missing_signer, production=False)
        mapping_errors = POLICY.validate_deploy_workflow(missing_mapping, production=False)
        empty_check_errors = POLICY.validate_deploy_workflow(missing_empty_check, production=False)
        gate_errors = POLICY.validate_deploy_workflow(missing_gate, production=False)

        self.assertTrue(
            any(
                '--signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT"' in error
                for error in signer_errors
            ),
            signer_errors,
        )
        self.assertTrue(
            any("FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT" in error for error in mapping_errors), mapping_errors
        )
        self.assertTrue(
            any(
                'if [[ -z "${FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT:-}" ]]; then' in error
                for error in empty_check_errors
            ),
            empty_check_errors,
        )
        self.assertTrue(any("Mint candidate probe identity" in error for error in gate_errors), gate_errors)

    def test_development_probe_signer_is_json_free(self) -> None:
        """Phase C credential rotation: no service-account key reaches the runner.

        Mirrors the minter guard test
        (backend/tests/unit/test_firebase_release_probe_token.py), which accepts
        only vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT as the
        --signer-service-account source: pin the dev desktop workflow to that
        shape and re-reject the retired key-staging path.
        """
        self.assertNotIn("secrets.GCP_SERVICE_ACCOUNT", self.dev)
        self.assertNotIn("FIREBASE_PROBE_SIGNER_B64", self.dev)
        self.assertNotIn("DESKTOP_BACKEND_PROBE_SIGNER_FILE", self.dev)
        self.assertIn("FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}", self.dev)
        self.assertIn('--signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT"', self.dev)

        restaged_key = self.dev.replace(
            "      - name: Mint candidate probe identity\n",
            "      - name: Mint candidate probe identity\n"
            "        env:\n"
            "          FIREBASE_PROBE_SIGNER_B64: ${{ secrets.GCP_SERVICE_ACCOUNT }}\n",
            1,
        )
        errors = POLICY.validate_deploy_workflow(restaged_key, production=False)
        self.assertTrue(any("GCP_SERVICE_ACCOUNT key secret" in error for error in errors), errors)

    def test_rejects_missing_or_conflicting_development_firestore_credentials(self) -> None:
        missing_mount = self.dev.replace(
            "            GEMINI_API_KEY=GEMINI_API_KEY:latest\n",
            "            /secrets/firebase/service-account.json=SERVICE_ACCOUNT_JSON:latest\n"
            "            GEMINI_API_KEY=GEMINI_API_KEY:latest\n",
            1,
        )
        without_google_adc_reset = self.dev.replace(
            "GOOGLE_APPLICATION_CREDENTIALS,",
            "",
            1,
        )
        without_service_account_reset = self.dev.replace(
            "SERVICE_ACCOUNT_JSON,",
            "",
            1,
        )
        runtime_signer = self.dev.replace(
            "            GEMINI_API_KEY=GEMINI_API_KEY:latest\n",
            "            GCP_SERVICE_ACCOUNT=GCP_SERVICE_ACCOUNT:latest\n"
            "            GEMINI_API_KEY=GEMINI_API_KEY:latest\n",
            1,
        )
        for credential_env in ("GOOGLE_APPLICATION_CREDENTIALS", "SERVICE_ACCOUNT_JSON"):
            with self.subTest(credential_env=credential_env):
                readded_credential = self.dev.replace(
                    "            FIREBASE_AUTH_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}\n",
                    "            FIREBASE_AUTH_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}\n"
                    f"            {credential_env}=/secrets/firebase/service-account.json\n",
                    1,
                )
                self.assertNotEqual(readded_credential, self.dev)
                errors = POLICY.validate_deploy_workflow(readded_credential, production=False)
                self.assertTrue(any("must not set" in error and credential_env in error for error in errors), errors)

        missing_errors = POLICY.validate_deploy_workflow(missing_mount, production=False)
        google_adc_errors = POLICY.validate_deploy_workflow(without_google_adc_reset, production=False)
        service_account_errors = POLICY.validate_deploy_workflow(without_service_account_reset, production=False)
        signer_errors = POLICY.validate_deploy_workflow(runtime_signer, production=False)

        self.assertTrue(any("SERVICE_ACCOUNT_JSON" in error for error in missing_errors), missing_errors)
        self.assertTrue(any("GOOGLE_APPLICATION_CREDENTIALS" in error for error in google_adc_errors), google_adc_errors)
        self.assertTrue(any("SERVICE_ACCOUNT_JSON" in error for error in service_account_errors), service_account_errors)
        self.assertTrue(any("must never become" in error for error in signer_errors), signer_errors)

    def test_rejects_mutable_image_and_direct_traffic_deploy(self) -> None:
        mutated = self.prod.replace(
            "gcr.io/${{ vars.GCP_PROJECT_ID }}/${{ env.SERVICE }}@${{ steps.build-image.outputs.digest }}",
            "gcr.io/${{ vars.GCP_PROJECT_ID }}/${{ env.SERVICE }}:latest",
        ).replace("          no_traffic: true\n", "")
        errors = POLICY.validate_deploy_workflow(mutated, production=True)
        self.assertTrue(any("immutable" in error for error in errors), errors)
        self.assertTrue(any("no_traffic" in error for error in errors), errors)

    def test_rejects_automatic_or_python_vector_production_deploy(self) -> None:
        mutated = self.prod.replace(
            "on:\n  workflow_dispatch:",
            "on:\n  push:\n    branches: [main]\n  workflow_dispatch:",
        ).replace("group: desktop-backend-prod", "group: deploy-backend-stack-prod")
        errors = POLICY.validate_deploy_workflow(mutated, production=True)
        self.assertTrue(any("manual" in error or "outside" in error for error in errors), errors)

    def test_requires_memorystore_tls_bindings(self) -> None:
        # Memorystore serves TLS only: the switch, the server CA and each endpoint secret are required.
        for binding in (
            "            REDIS_DB_TLS=true\n",
            "            REDIS_DB_TLS_CA_CERT=REDIS_MEMORYSTORE_CA_CERT:latest\n",
            "            REDIS_DB_PASSWORD=REDIS_MEMORYSTORE_AUTH:latest\n",
            "            REDIS_DB_HOST=REDIS_MEMORYSTORE_HOST:latest\n",
            "            REDIS_DB_PORT=REDIS_MEMORYSTORE_PORT:latest\n",
        ):
            self.assertIn(binding, self.prod)
            with self.subTest(binding=binding.strip()):
                errors = POLICY.validate_deploy_workflow(self.prod.replace(binding, "", 1), production=True)
                self.assertTrue(any(binding.strip() in error for error in errors), errors)

    def test_rejects_legacy_production_secret_bindings(self) -> None:
        generic_mappings = (
            ("GEMINI_API_KEY", "DESKTOP_GEMINI_API_KEY"),
            ("FIREBASE_API_KEY", "DESKTOP_FIREBASE_API_KEY"),
            ("REDIS_DB_PASSWORD", "REDIS_MEMORYSTORE_AUTH"),
            ("REDIS_DB_HOST", "REDIS_MEMORYSTORE_HOST"),
            ("REDIS_DB_PORT", "REDIS_MEMORYSTORE_PORT"),
        )
        for environment_key, secret_name in generic_mappings:
            legacy = f"{environment_key}={environment_key}:latest"
            mutated = self.prod.replace(
                f"{environment_key}={secret_name}:latest",
                legacy,
                1,
            )
            with self.subTest(legacy=legacy):
                errors = POLICY.validate_deploy_workflow(mutated, production=True)
                self.assertTrue(any(legacy in error for error in errors), errors)

        for pinecone_key in ("PINECONE_API_KEY", "PINECONE_HOST"):
            binding = f"{pinecone_key}={pinecone_key}:latest"
            mutated = self.prod.replace(
                "            ANTHROPIC_API_KEY=DESKTOP_ANTHROPIC_API_KEY:latest\n",
                f"            {binding}\n"
                "            ANTHROPIC_API_KEY=DESKTOP_ANTHROPIC_API_KEY:latest\n",
                1,
            )
            with self.subTest(binding=binding):
                errors = POLICY.validate_deploy_workflow(mutated, production=True)
                self.assertTrue(any(f"{pinecone_key}=" in error for error in errors), errors)

        missing_removal = self.prod.replace(
            "            --remove-secrets=PINECONE_API_KEY,PINECONE_HOST,AGENT_ANTHROPIC_API_KEY,AGENT_GEMINI_API_KEY,DESKTOP_LEGACY_ANTHROPIC_KEY,/secrets/firebase/service-account.json\n",
            "",
            1,
        )
        self.assertNotEqual(missing_removal, self.prod)
        errors = POLICY.validate_deploy_workflow(missing_removal, production=True)
        self.assertTrue(any("--remove-secrets=PINECONE_API_KEY,PINECONE_HOST" in error for error in errors), errors)

    def test_rejects_retired_desktop_config_key_binding_or_missing_removal(self) -> None:
        binding = "            DESKTOP_LEGACY_ANTHROPIC_KEY=DESKTOP_LEGACY_ANTHROPIC_KEY:latest\n"
        anchor = "            ANTHROPIC_API_KEY=DESKTOP_ANTHROPIC_API_KEY:latest\n"
        for production, text in ((True, self.prod), (False, self.dev)):
            with self.subTest(production=production):
                self.assertEqual(POLICY.validate_deploy_workflow(text, production=production), [])
                rebound = text.replace(anchor, anchor + binding, 1)
                self.assertNotEqual(rebound, text)
                errors = POLICY.validate_deploy_workflow(rebound, production=production)
                self.assertTrue(
                    any("DESKTOP_LEGACY_ANTHROPIC_KEY=" in e or "retired desktop" in e for e in errors),
                    errors,
                )
                unremoved = text.replace("AGENT_GEMINI_API_KEY,DESKTOP_LEGACY_ANTHROPIC_KEY,", "AGENT_GEMINI_API_KEY,", 1)
                self.assertNotEqual(unremoved, text)
                errors = POLICY.validate_deploy_workflow(unremoved, production=production)
                self.assertTrue(any("--remove-secrets=" in error for error in errors), errors)

    def test_rejects_missing_release_compatibility_gate(self) -> None:
        mutated = self.stable.replace("Verify live desktop-backend chat compatibility", "Compatibility omitted")
        errors = POLICY.validate_desktop_release_gates(mutated)
        self.assertTrue(any("desktop_promote_prod.yml" in error for error in errors), errors)

    def test_requires_private_network_egress_on_each_request_service(self) -> None:
        contracts = (
            "--network=${{ vars.CLOUD_RUN_VPC_NETWORK }}",
            "--subnet=${{ vars.CLOUD_RUN_VPC_SUBNET }}",
            "--vpc-egress=private-ranges-only",
        )
        for workflow, production, step in (
            (self.dev, False, "Deploy desktop-backend to Cloud Run"),
            (self.prod, True, "Deploy production candidate at zero traffic"),
        ):
            with self.subTest(production=production):
                start = workflow.index(f"      - name: {step}\n")
                end = workflow.find("\n      - ", start + 1)
                block = workflow[start:] if end < 0 else workflow[start:end]
                for contract in contracts:
                    with self.subTest(contract=contract):
                        mutated_block = block.replace(contract, "", 1)
                        mutated = workflow[:start] + mutated_block + workflow[start + len(block) :]
                        errors = POLICY.validate_deploy_workflow(mutated, production=production)
                        self.assertTrue(any(contract in error and "request service" in error for error in errors), errors)


    def test_requires_llm_gateway_wiring_on_each_request_service(self) -> None:
        """An unset feature mode silently routes managed desktop chat to Anthropic."""
        contracts = (
            "OMI_LLM_GATEWAY_URL=${{ steps.gateway-serving.outputs.gateway_url }}",
            "OMI_LLM_GATEWAY_FEATURE_MODE=gateway",
            "OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE=true",
            "OMI_LLM_CHAT_AGENT_ROUTE=gateway",
            "OMI_LLM_GATEWAY_SERVICE_TOKEN=OMI_LLM_GATEWAY_SERVICE_TOKEN:latest",
        )
        for workflow, production, step in (
            (self.dev, False, "Deploy desktop-backend to Cloud Run"),
            (self.prod, True, "Deploy production candidate at zero traffic"),
        ):
            with self.subTest(production=production):
                start = workflow.index(f"      - name: {step}\n")
                end = workflow.find("\n      - ", start + 1)
                block = workflow[start:] if end < 0 else workflow[start:end]
                for contract in contracts:
                    with self.subTest(contract=contract):
                        mutated_block = block.replace(contract, "", 1)
                        mutated = workflow[:start] + mutated_block + workflow[start + len(block) :]
                        errors = POLICY.validate_deploy_workflow(mutated, production=production)
                        self.assertTrue(
                            any(contract in error and "LLM gateway binding" in error for error in errors), errors
                        )

    def test_requires_the_gateway_serving_gate(self) -> None:
        for workflow, production in ((self.dev, False), (self.prod, True)):
            with self.subTest(production=production):
                mutated = workflow.replace("verify-llm-gateway-serving.py", "gateway-gate-omitted.py")
                errors = POLICY.validate_deploy_workflow(mutated, production=production)
                self.assertTrue(any("LLM gateway serving gate" in error for error in errors), errors)


    def test_rejects_development_serving_with_a_development_firebase_project(self) -> None:
        mutated = self.dev.replace(
            "FIREBASE_AUTH_PROJECT_ID: based-hardware",
            "FIREBASE_AUTH_PROJECT_ID: based-hardware-dev",
            1,
        ).replace(
            "FIREBASE_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}",
            "FIREBASE_PROJECT_ID=based-hardware-dev",
            1,
        )
        errors = POLICY.validate_deploy_workflow(mutated, production=False)
        self.assertTrue(any("production Firebase project" in error for error in errors), errors)

    def test_requires_isolated_runtime_env_for_each_development_deployment(self) -> None:
        for step in ("Deploy desktop-backend to Cloud Run",):
            with self.subTest(step=step):
                start = self.dev.index(f"      - name: {step}\n")
                end = self.dev.find("\n      - name: ", start + 1)
                block = self.dev[start:] if end < 0 else self.dev[start:end]
                mutated_block = block.replace(
                    "GOOGLE_CLOUD_PROJECT=${{ vars.GCP_PROJECT_ID }}",
                    "GOOGLE_CLOUD_PROJECT=${{ env.FIREBASE_AUTH_PROJECT_ID }}",
                    1,
                )
                mutated = self.dev[:start] + mutated_block + self.dev[start + len(block):]
                errors = POLICY.validate_deploy_workflow(mutated, production=False)
                self.assertTrue(any(step in error and "GOOGLE_CLOUD_PROJECT" in error for error in errors), errors)

                for env_var in (
                    "FIREBASE_AUTH_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}",
                    "FIREBASE_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}",
                    "GOOGLE_CLOUD_PROJECT=${{ vars.GCP_PROJECT_ID }}",
                ):
                    with self.subTest(step=step, env_var=env_var):
                        commented_block = block.replace(env_var, f"# {env_var}", 1)
                        mutated = self.dev[:start] + commented_block + self.dev[start + len(block):]
                        errors = POLICY.validate_deploy_workflow(mutated, production=False)
                        self.assertTrue(any(step in error and env_var in error for error in errors), errors)

                        unnamed_peer = (
                            "\n      - uses: actions/checkout@v4\n"
                            "        env_vars: |\n"
                            f"          {env_var}\n"
                        )
                        mutated = self.dev[:start] + commented_block + unnamed_peer + self.dev[start + len(block):]
                        errors = POLICY.validate_deploy_workflow(mutated, production=False)
                        self.assertTrue(any(step in error and env_var in error for error in errors), errors)

    def test_production_runs_keyless_and_rejects_a_remounted_key(self) -> None:
        self.assertEqual(POLICY.validate_deploy_workflow(self.prod, production=True), [])
        without_identity = self.prod.replace(
            "            --service-account=desktop-backend-runtime@based-hardware.iam.gserviceaccount.com\n", "", 1
        )
        self.assertNotEqual(without_identity, self.prod)
        errors = POLICY.validate_deploy_workflow(without_identity, production=True)
        self.assertTrue(any("desktop-backend-runtime" in error for error in errors), errors)
        remounted = self.prod.replace(
            "            GEMINI_API_KEY=DESKTOP_GEMINI_API_KEY:latest\n",
            "            /secrets/firebase/service-account.json=SERVICE_ACCOUNT_JSON:latest\n"
            "            GEMINI_API_KEY=DESKTOP_GEMINI_API_KEY:latest\n",
            1,
        )
        self.assertNotEqual(remounted, self.prod)
        errors = POLICY.validate_deploy_workflow(remounted, production=True)
        self.assertTrue(any("SERVICE_ACCOUNT_JSON:latest" in error for error in errors), errors)

    def test_requires_the_keyless_dev_runtime_identity(self) -> None:
        self.assertEqual(POLICY.validate_deploy_workflow(self.dev, production=False), [])
        without_identity = self.dev.replace(
            "            --service-account=dev-backend-runtime@based-hardware-dev.iam.gserviceaccount.com\n",
            "",
            1,
        )
        self.assertNotEqual(without_identity, self.dev)
        errors = POLICY.validate_deploy_workflow(without_identity, production=False)
        self.assertTrue(any("keyless dev-backend-runtime" in error for error in errors), errors)
        restaged_path = self.dev.replace(
            "            FIREBASE_AUTH_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}\n",
            "            FIREBASE_AUTH_PROJECT_ID=${{ env.FIREBASE_AUTH_PROJECT_ID }}\n"
            "            FIREBASE_AUTH_CREDENTIALS_PATH=/secrets/firebase/service-account.json\n",
            1,
        )
        errors = POLICY.validate_deploy_workflow(restaged_path, production=False)
        self.assertTrue(any("must not mount" in error for error in errors), errors)

    def test_rejects_baked_credentials_or_python_contract_version_drift(self) -> None:
        errors = POLICY.validate_contract_sources(
            dockerfile=self.dockerfile + "\nCOPY google-credentials.json /app/google-credentials.json\n",
            python_health=self.python_health.replace(
                '"status": "healthy",',
                '"status": "unhealthy",',
                1,
            ),
            python_chat=self.python_chat.replace(
                "x_omi_chat_contract_version not in {None, '1'}",
                "x_omi_chat_contract_version not in {None, '2'}",
                1,
            ),
        )
        self.assertEqual(len(errors), 3, errors)

    def test_rejects_automatic_recovery_or_unready_revision(self) -> None:
        mutated = self.recovery.replace(
            "on:\n  workflow_dispatch:",
            "on:\n  push:\n    branches: [main]\n  workflow_dispatch:",
        ).replace('ready.get("status") != "True"', 'ready.get("status") != "False"')
        errors = POLICY.validate_recovery_workflow(mutated)
        self.assertTrue(any("manual traffic-only" in error for error in errors), errors)
        self.assertTrue(any("Ready" in error or "ready" in error for error in errors), errors)

    def test_recovery_requires_checked_out_controls_for_traffic_verification(self) -> None:
        mutated = self.recovery.replace("      - name: Checkout recovery controls\n        uses: actions/checkout@v7\n\n", "", 1)

        errors = POLICY.validate_recovery_workflow(mutated)

        self.assertTrue(any("Checkout recovery controls" in error for error in errors), errors)

    def test_rejects_workflow_chat_contract_drift(self) -> None:
        mutated = self.dev.replace("CHAT_CONTRACT_VERSION: '1'", "CHAT_CONTRACT_VERSION: '2'")
        errors = POLICY.validate_deploy_workflow(mutated, production=False)
        self.assertTrue(any("CHAT_CONTRACT_VERSION" in error for error in errors), errors)

    def test_accepts_buildx_index_cloud_run_platform_child(self) -> None:
        evidence = LINEAGE.verify_lineage(
            build_image_reference=f"{REPOSITORY}@{INDEX_DIGEST}",
            runtime_image_reference=f"{REPOSITORY}@{RUNTIME_DIGEST}",
            manifest=_buildx_index(),
        )
        self.assertEqual(evidence["build_image"]["digest"], INDEX_DIGEST)
        self.assertEqual(evidence["runtime_image"]["digest"], RUNTIME_DIGEST)
        self.assertEqual(evidence["desktop_backend_oci_index_digest"], INDEX_DIGEST)
        self.assertEqual(evidence["desktop_backend_platform_digest"], RUNTIME_DIGEST)
        self.assertEqual(evidence["lineage"]["selected_manifest_digest"], RUNTIME_DIGEST)
        self.assertEqual(evidence["lineage"]["kind"], "image-index-platform-child")

    def test_rejects_tag_stale_digest_and_wrong_platform(self) -> None:
        cases = (
            (
                f"{REPOSITORY}:01c0eae627bc",
                _buildx_index(),
                "exact sha256 digest",
            ),
            (
                f"{REPOSITORY}@sha256:{'d' * 64}",
                _buildx_index(),
                "selects",
            ),
            (
                f"{REPOSITORY}@{RUNTIME_DIGEST}",
                _buildx_index(runtime_platform={"architecture": "arm64", "os": "linux"}),
                "exactly one linux/amd64",
            ),
        )
        for runtime_reference, manifest, message in cases:
            with self.subTest(runtime_reference=runtime_reference, message=message):
                with self.assertRaisesRegex(LINEAGE.LineageError, message):
                    LINEAGE.verify_lineage(
                        build_image_reference=f"{REPOSITORY}@{INDEX_DIGEST}",
                        runtime_image_reference=runtime_reference,
                        manifest=manifest,
                    )

    def test_rejects_attestation_descriptor_claiming_runtime_platform(self) -> None:
        manifest = _buildx_index()
        runtime_descriptor = manifest["manifests"][0]
        runtime_descriptor["annotations"] = {"vnd.docker.reference.type": "attestation-manifest"}
        with self.assertRaisesRegex(LINEAGE.LineageError, "attestation"):
            LINEAGE.verify_lineage(
                build_image_reference=f"{REPOSITORY}@{INDEX_DIGEST}",
                runtime_image_reference=f"{REPOSITORY}@{RUNTIME_DIGEST}",
                manifest=manifest,
            )

    def test_rejects_annotations_with_non_string_values(self) -> None:
        manifest = _buildx_index()
        runtime_descriptor = manifest["manifests"][0]
        runtime_descriptor["annotations"] = {"vnd.docker.reference.type": 7}
        with self.assertRaisesRegex(LINEAGE.LineageError, "string-to-string"):
            LINEAGE.verify_lineage(
                build_image_reference=f"{REPOSITORY}@{INDEX_DIGEST}",
                runtime_image_reference=f"{REPOSITORY}@{RUNTIME_DIGEST}",
                manifest=manifest,
            )

    def test_rejects_non_v2_manifest_schema(self) -> None:
        manifest = _buildx_index()
        manifest["schemaVersion"] = 1
        with self.assertRaisesRegex(LINEAGE.LineageError, "schema version 2"):
            LINEAGE.verify_lineage(
                build_image_reference=f"{REPOSITORY}@{INDEX_DIGEST}",
                runtime_image_reference=f"{REPOSITORY}@{RUNTIME_DIGEST}",
                manifest=manifest,
            )

    def test_rejects_candidate_evidence_bound_to_index_instead_of_runtime_child(self) -> None:
        mutated = self.dev.replace(
            '--expected-image-digest="${{ steps.verify-image-lineage.outputs.runtime_digest }}"',
            '--expected-image-digest="${{ steps.build-image.outputs.digest }}"',
        )
        errors = POLICY.validate_deploy_workflow(mutated, production=False)
        self.assertTrue(any("verify-image-lineage.outputs.runtime_digest" in error for error in errors), errors)

    # RevisionStatus in the Cloud Run v1 API has no per-container digest map: its
    # legacy image-digest field is a single-container scalar that is empty on any
    # multi-container revision. The Managed Prometheus sidecar (#11998) made every
    # desktop-backend candidate two-container, so both workflows switched to
    # extracting the runtime image from the named "desktop-backend-1" container in
    # `gcloud run revisions describe --format=json` instead. Regression-guard both
    # properties: the legacy field must not come back, and the extraction filter
    # actually resolves the right image out of a realistic two-container revision.

    def test_neither_deploy_workflow_reads_the_legacy_single_container_digest_field(self) -> None:
        legacy_field = "status" + "." + "imageDigest"
        for name, text in (("dev", self.dev), ("prod", self.prod)):
            with self.subTest(workflow=name):
                self.assertNotIn(legacy_field, text)
                self.assertIn('select(.name == "desktop-backend-1")', text)
                self.assertIn("--format=json", text)

    def _extract_runtime_image_jq_filter(self, text: str) -> str:
        match = re.search(r"jq -er '(.*?)'\)\"", text, re.DOTALL)
        assert match, "expected an inline jq filter selecting the desktop-backend-1 image"
        return match.group(1)

    def _run_runtime_image_filter(self, jq_filter: str, revision: dict[str, object]) -> subprocess.CompletedProcess:
        assert shutil.which("jq"), "jq must be installed to exercise the workflow's extraction filter"
        return subprocess.run(
            ["jq", "-er", jq_filter],
            input=json.dumps(revision),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_production_desktop_does_not_mount_unused_v2_redis(self) -> None:
        for binding in (
            "PROACTIVITY_REDIS_HOST=redis-13151.c1.us-central1-2.gce.redns.redis-cloud.com",
            "PROACTIVITY_REDIS_PORT=13151",
            "PROACTIVITY_REDIS_PASSWORD=REDIS_DB_PASSWORD:latest",
        ):
            with self.subTest(binding=binding):
                self.assertNotIn(binding, self.prod)
                mutated = self.prod.replace("          secrets: |", f"            {binding}\n          secrets: |", 1)
                self.assertNotEqual(mutated, self.prod)
                errors = POLICY.validate_deploy_workflow(mutated, production=True)
                self.assertTrue(any("PROACTIVITY_REDIS_" in error for error in errors), errors)

    def test_runtime_image_filter_selects_desktop_backend_container_on_two_container_revision(self) -> None:
        expected_image = (
            "gcr.io/based-hardware-dev/desktop-backend@sha256:"
            "b6c51555ebd7274728ccb79e0f2957fd1f6761d469aa51d5eb999d2debc6b706"
        )
        # A realistic post-#11998 candidate revision: two containers, and the legacy
        # status.imageDigest scalar left absent, exactly as Cloud Run returns it.
        revision = {
            "spec": {
                "containers": [
                    {
                        "name": "collector",
                        "image": "gcr.io/based-hardware-dev/collector@sha256:" + "a" * 64,
                    },
                    {
                        "name": "desktop-backend-1",
                        "image": expected_image,
                    },
                ]
            },
            "status": {},
        }
        for name, text in (("dev", self.dev), ("prod", self.prod)):
            with self.subTest(workflow=name):
                jq_filter = self._extract_runtime_image_jq_filter(text)
                result = self._run_runtime_image_filter(jq_filter, revision)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected_image)

    def test_runtime_image_filter_rejects_missing_or_duplicated_desktop_backend_container(self) -> None:
        image = "gcr.io/based-hardware-dev/desktop-backend@sha256:" + "b" * 64
        cases = {
            "no desktop-backend-1 container": {
                "spec": {
                    "containers": [
                        {"name": "collector", "image": "gcr.io/based-hardware-dev/collector@sha256:" + "a" * 64}
                    ]
                },
                "status": {},
            },
            "duplicated desktop-backend-1 container": {
                "spec": {
                    "containers": [
                        {"name": "desktop-backend-1", "image": image},
                        {"name": "desktop-backend-1", "image": image},
                    ]
                },
                "status": {},
            },
            "empty image string": {
                "spec": {"containers": [{"name": "desktop-backend-1", "image": ""}]},
                "status": {},
            },
        }
        for name, text in (("dev", self.dev), ("prod", self.prod)):
            jq_filter = self._extract_runtime_image_jq_filter(text)
            for case_name, revision in cases.items():
                with self.subTest(workflow=name, case=case_name):
                    result = self._run_runtime_image_filter(jq_filter, revision)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("expected exactly one desktop-backend-1 container image", result.stderr)

    def test_agent_vm_sha_reuse_guard_rejects_python_repr_boolean(self) -> None:
        broken = (
            "      - name: Resolve Agent VM SHA release\n"
            "        run: |\n"
            "          python backend/scripts/resolve_agent_vm_sha_release.py\n"
            '          reuse="$(python3 -c \'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reuse"])\' '
            '"$RUNNER_TEMP/agent-vm-sha-release.json")"\n'
            '          if [[ "$reuse" == "true" ]]; then\n'
        )
        errors = POLICY.validate_deploy_workflow(broken, production=False)
        self.assertTrue(any("Python repr" in error for error in errors))

    def test_agent_vm_sha_reuse_guard_catches_dollar_brace_reuse_compare(self) -> None:
        broken = (
            "      - name: Resolve Agent VM SHA release\n"
            "        run: |\n"
            "          python backend/scripts/resolve_agent_vm_sha_release.py\n"
            '          reuse="$(python3 -c \'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reuse"])\' '
            '"$RUNNER_TEMP/agent-vm-sha-release.json")"\n'
            '          if [[ "${reuse}" == "true" ]]; then\n'
        )
        errors = POLICY.validate_deploy_workflow(broken, production=False)
        self.assertTrue(any("Python repr" in error for error in errors))

    def test_agent_vm_sha_reuse_guard_rejects_unrelated_helper_mention(self) -> None:
        broken = (
            "      - name: Other step\n"
            "        run: python .github/scripts/workflow_json_field_for_shell.py\n"
            "      - name: Resolve Agent VM SHA release\n"
            "        run: |\n"
            "          python backend/scripts/resolve_agent_vm_sha_release.py\n"
            '          reuse="$(python3 -c \'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["reuse"])\' '
            '"$RUNNER_TEMP/agent-vm-sha-release.json")"\n'
            '          if [[ "$reuse" == "true" ]]; then\n'
        )
        errors = POLICY.validate_deploy_workflow(broken, production=False)
        self.assertTrue(any("Python repr" in error for error in errors))
        self.assertTrue(any("shell-safe reuse extraction" in error for error in errors))

    def _agent_vm_resolver_step(self, *, reuse_extract: str, reuse_compare: str = 'if [[ "$reuse" == "true" ]]; then') -> str:
        return (
            "      - name: Resolve Agent VM SHA release\n"
            "        run: |\n"
            "          python backend/scripts/resolve_agent_vm_sha_release.py\n"
            f"          {reuse_extract}\n"
            f"          {reuse_compare}\n"
        )

    def test_agent_vm_sha_reuse_guard_accepts_json_dumps_extract(self) -> None:
        snippet = (
            'reuse="$(python3 -c \'import json,sys; print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8"))["reuse"]))\' '
            '"$RUNNER_TEMP/agent-vm-sha-release.json")"'
        )
        text = self._agent_vm_resolver_step(reuse_extract=snippet)
        errors = POLICY.validate_deploy_workflow(text, production=False)
        reuse_errors = [error for error in errors if "reuse" in error.lower() or "Python repr" in error]
        self.assertEqual(reuse_errors, [])

    def test_agent_vm_sha_reuse_guard_accepts_workflow_json_field_helper(self) -> None:
        snippet = (
            'reuse="$(python3 .github/scripts/workflow_json_field_for_shell.py '
            '"$RUNNER_TEMP/agent-vm-sha-release.json" reuse)"'
        )
        text = self._agent_vm_resolver_step(reuse_extract=snippet)
        errors = POLICY.validate_deploy_workflow(text, production=False)
        reuse_errors = [error for error in errors if "reuse" in error.lower() or "Python repr" in error]
        self.assertEqual(reuse_errors, [])

    def test_live_desktop_backend_workflows_do_not_use_python_repr_reuse_extract(self) -> None:
        broken = 'print(json.load(open(sys.argv[1], encoding="utf-8"))["reuse"])'
        self.assertNotIn(broken, self.dev)
        self.assertNotIn(broken, self.prod)


if __name__ == "__main__":
    unittest.main()
