"""Regression tests for the backend OpenAI gateway boundary."""

import ast
import unittest
from unittest.mock import patch

import check_openai_gateway_boundary as boundary

from check_openai_gateway_boundary import ROOT, OpenAISignals, bindings, go_signals, python_signals


class OpenAIGatewayBoundaryTest(unittest.TestCase):
    def test_direct_workload_credentials(self):
        # Parse only. Importing these workloads can initialize live clients.
        workloads = (
            (
                'scripts/rag/_shared.py',
                'OpenAIEmbeddings',
                'api_key',
                'SecretStr(os.environ["OMI_RAG_OPERATOR_OPENAI_API_KEY"])',
                1,
            ),
            (
                'scripts/stt/h_brainstorming.py',
                'OpenAI',
                'api_key',
                'os.environ["OMI_STT_EXPERIMENT_OPENAI_API_KEY"]',
                1,
            ),
            (
                'scripts/smoke-llm-gateway-openai-schemas.py',
                'OpenAICompatibleChatCompletionProvider',
                'api_key_env',
                '"OMI_GATEWAY_SCHEMA_SMOKE_OPENAI_API_KEY"',
                1,
            ),
            (
                'tests/eval/test_proactive_tools_eval.py',
                'ChatOpenAI',
                'api_key',
                'SecretStr(os.environ["OMI_PROACTIVE_EVAL_OPENAI_API_KEY"])',
                2,
            ),
        )
        for path, client, keyword, expected, count in workloads:
            with self.subTest(path=path):
                tree = ast.parse((ROOT / 'backend' / path).read_text(encoding='utf-8'))
                calls = [
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == client
                ]
                self.assertEqual(len(calls), count)
                for call in calls:
                    with self.subTest(line=call.lineno):
                        value = self.credential_expression(tree, call, keyword)
                        self.assertTrue(
                            ast.dump(value) == ast.dump(ast.parse(expected, mode='eval').body),
                            f'{client} requires {keyword}={expected}',
                        )

    def credential_expression(self, tree, call, keyword):
        values = [kw.value for kw in call.keywords if kw.arg == keyword]
        self.assertEqual(len(values), 1, f'Missing explicit {keyword}')
        value = values[0]
        if not isinstance(value, ast.Name):
            return value

        # Smoke and eval use a single module assignment. Reject ambiguous aliases.
        writes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == value.id
        ]
        self.assertEqual(len(writes), 1, f'Expected a single assignment to {value.id}')
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and stmt.targets == writes and stmt.lineno < call.lineno:
                return stmt.value
        self.fail(f'Expected a module assignment to {value.id} before the client call')

    def test_langchain_chat_models_import_is_counted_as_direct_sdk_access(self):
        for import_line, client in (
            ('from langchain_openai.chat_models import ChatOpenAI', 'ChatOpenAI'),
            ('from langchain_openai.chat_models import ChatOpenAI as DirectChat', 'DirectChat'),
        ):
            with self.subTest(import_line=import_line):
                tree = ast.parse(f'{import_line}\n{client}(model="gpt-4o-mini")\n')
                signals = OpenAISignals(tree).locations
                self.assertEqual(signals, {('<module>', 'langchain_openai.ChatOpenAI'): [(2, 0)]})

    def test_sdk_aliases_and_grandfathered_scope(self):
        for module, client in (
            ('openai', 'OpenAI'),
            ('anthropic', 'AsyncAnthropic'),
            ('google.genai', 'Client'),
            ('google.generativeai', 'GenerativeModel'),
            ('soniox', 'SonioxClient'),
            ('modulate', 'Client'),
            ('deepgram', 'DeepgramClient'),
            ('pinecone', 'Pinecone'),
        ):
            with self.subTest(module=module):
                old = f'from {module} import {client} as Direct\ndef legacy(): return Direct()'
                self.assertTrue(python_signals(old))
                self.assertFalse(python_signals(old) - python_signals(old))
                self.assertTrue(python_signals(old + '\ndef extra(): return Direct()') - python_signals(old))
        self.assertFalse(
            python_signals(
                'from google import genai\nclient = genai.Client(vertexai=True)\nclient.models.generate_content()'
            )
        )
        self.assertFalse(python_signals('os.getenv("GOOGLE_CALENDAR_API_KEY")'))

    def test_direct_key_bindings_and_hosts(self):
        for vendor, host in (
            ('OPENAI', 'api.openai.com'),
            ('ANTHROPIC', 'api.anthropic.com'),
            ('GEMINI', 'generativelanguage.googleapis.com'),
            ('SONIOX', 'stt-rt.soniox.com'),
            ('MODULATE', 'platform.modulate.ai'),
            ('DEEPGRAM', 'api.deepgram.com'),
            ('PINECONE', 'example.svc.us-east1.pinecone.io'),
        ):
            with self.subTest(vendor=vendor):
                key = vendor + '_API_KEY'
                self.assertTrue(python_signals(f'os.environ["{key}"]'))
                self.assertTrue(go_signals(f'os.LookupEnv("{key}")'))
                self.assertTrue(bindings(f'env: [{{name: {key}}}]'))
                self.assertTrue(python_signals(f'get("https://{host}/v1")'))
                self.assertTrue(go_signals(f'get("https://{host}/v1")'))
        self.assertFalse(bindings('llm_gateway: {env: {OPENAI_API_KEY: secret}}'))
        self.assertFalse(go_signals('// get("https://api.deepgram.com/")'))

    def test_only_the_routine_trigger_of_a_persons_own_claude_is_accepted(self):
        routine = 'https://api.anthropic.com/v1/claude_code/routines/'
        self.assertFalse(python_signals(f'def url(id): return f"{routine}{{id}}/fire"'))
        for other in (
            'https://api.anthropic.com/v1/messages',
            'https://api.anthropic.com/v1/claude_code/sessions',
            f'{routine}x https://api.anthropic.com/v1/messages',
        ):
            with self.subTest(other=other):
                self.assertTrue(python_signals(f'post("{other}")'))
                self.assertTrue(python_signals(f'URL = "{other}"'))

    def test_paid_modulate_endpoint_is_grandfathered_only_in_its_original_scope(self):
        for path, old, extra in (
            (
                'backend/modulate.py',
                'url = "https://modulate-developer-apis.com/api/velma-2-stt-batch"',
                'def fresh(): return "wss://modulate-developer-apis.com/api/velma-2-stt-streaming"',
            ),
            (
                'backend-go/modulate.go',
                'const origin = "https://modulate-developer-apis.com"',
                'func fresh() { dial("wss://modulate-developer-apis.com/api/velma-2-stt-streaming") }',
            ),
        ):
            with self.subTest(path=path), patch.object(
                boundary, 'changed', return_value=[(path, old, old + '\n' + extra)]
            ):
                errors = list(boundary.new_access('base'))
                self.assertEqual(len(errors), 1)
                self.assertIn('fresh', errors[0])
                self.assertIn('modulate-developer-apis.com', errors[0])

    def test_go_gateway_exemption_is_directory_scoped(self):
        files = {
            'backend-go/cmd/gatewayd/main.go': 'os.Getenv("OPENAI_API_KEY")',
            'backend-go/deploy/gatewayd/values-prod.yaml': 'env: [ANTHROPIC_API_KEY]',
            'backend-go/cmd/gatewayd-other/main.go': 'os.Getenv("OPENAI_API_KEY")',
            'backend-go/deploy/workerd/values-prod.yaml': 'env: [ANTHROPIC_API_KEY]',
        }
        with patch.object(boundary, 'changed', return_value=[(path, None, text) for path, text in files.items()]):
            self.assertEqual([item.split(':')[0] for item in boundary.new_access('base')], list(files)[2:])
        # The legacy OpenAI inventory must use the same exception.
        with patch.object(boundary.subprocess, 'check_output', return_value='\0'.join(files).encode()), patch.object(
            boundary.Path, 'is_file', return_value=True
        ):
            self.assertEqual(list(boundary.source_paths()), ['backend-go/cmd/gatewayd-other/main.go'])

    def test_go_sdk_reuse(self):
        old = 'import direct "github.com/anthropics/anthropic-sdk-go"\nfunc old() { direct.NewClient() }'
        self.assertTrue(go_signals(old + '\nfunc fresh() { direct.NewClient() }') - go_signals(old))
        self.assertTrue(go_signals('import "google.golang.org/genai"'))

    def test_forbidden_env_list_values_only_are_exempt(self):
        # Removing a vendor key via a flat list directly under forbidden_env passes.
        self.assertFalse(bindings('job:\n  forbidden_env:\n    - SONIOX_API_KEY\n    - DEEPGRAM_API_KEY\n'))

        # The same key in env, in secrets, or in any other list still fails.
        self.assertTrue(bindings('job:\n  env:\n    SONIOX_API_KEY: "1"\n'))
        self.assertTrue(bindings('job:\n  secrets:\n    SONIOX_API_KEY:\n      secret: SONIOX_API_KEY\n'))
        self.assertTrue(bindings('job:\n  other_list:\n    - SONIOX_API_KEY\n'))

        # A mapping under forbidden_env, or non-string entries inside a forbidden_env list, still fail.
        self.assertTrue(bindings('job:\n  forbidden_env:\n    SONIOX_API_KEY: "1"\n'))
        self.assertTrue(bindings('job:\n  forbidden_env:\n    - {SONIOX_API_KEY: "1"}\n'))
        self.assertTrue(bindings('job:\n  forbidden_env:\n    - [SONIOX_API_KEY]\n'))

        # Adding a key to both forbidden_env and env still fails on the env binding.
        both = 'job:\n  forbidden_env:\n    - SONIOX_API_KEY\n  env:\n    SONIOX_API_KEY: "1"\n'
        self.assertTrue(bindings(both))

        # End-to-end diff check via new_access: adding to forbidden_env passes, adding to env fails.
        base = 'job:\n  forbidden_env: []\n'
        with patch.object(
            boundary,
            'changed',
            return_value=[
                ('backend/deploy/runtime_env/_base.yaml', base, 'job:\n  forbidden_env:\n    - SONIOX_API_KEY\n')
            ],
        ):
            self.assertEqual(list(boundary.new_access('base')), [])
        with patch.object(
            boundary,
            'changed',
            return_value=[('backend/deploy/runtime_env/_base.yaml', base, both)],
        ):
            errors = list(boundary.new_access('base'))
            self.assertEqual(len(errors), 1)
            self.assertIn('SONIOX_API_KEY', errors[0])


if __name__ == '__main__':
    unittest.main()
