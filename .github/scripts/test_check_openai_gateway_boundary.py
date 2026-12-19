"""Regression tests for the backend OpenAI gateway boundary."""

import ast
import unittest

from check_openai_gateway_boundary import ROOT, OpenAISignals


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


if __name__ == '__main__':
    unittest.main()
