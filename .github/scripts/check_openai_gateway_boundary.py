"""Reject new OpenAI SDK access and provider URLs outside the backend gateway."""

import ast
from collections import defaultdict
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OPENAI_HOST = re.compile(r'(?<![\w.-])api\.openai\.com(?![\w.-])', re.IGNORECASE)
GO_SDK = re.compile(r'"github\.com/(?:openai/openai-go|sashabaranov/go-openai)(?:/[^"]*)?"')
SDK_CLIENTS = {
    'openai': {'OpenAI', 'AsyncOpenAI', 'Client', 'AsyncClient', 'AzureOpenAI', 'AsyncAzureOpenAI'},
    'langchain_openai': {'ChatOpenAI', 'OpenAI', 'OpenAIEmbeddings', 'AzureChatOpenAI', 'AzureOpenAIEmbeddings'},
}
BACKEND_CLIENTS = {
    'llm_gateway.gateway.providers': {'OpenAICompatibleChatCompletionProvider'},
    'utils.llm.clients': {'get_openai_chat', 'llm_mini'},
    'utils.llm.providers': {'get_default_client', 'get_or_create_openai_compatible_llm'},
    'utils.other.chat_file': {'_get_async_openai', '_get_sync_openai'},
}
SDK_RESOURCES = {
    'audio',
    'batches',
    'beta',
    'chat',
    'completions',
    'embeddings',
    'evals',
    'files',
    'fine_tuning',
    'images',
    'models',
    'moderations',
    'realtime',
    'responses',
    'uploads',
    'vector_stores',
}

# Each entry pins one signal to a qualified scope and an occurrence count.
# The credential/rollout owners and justification are recorded in
# backend/docs/llm/openai-gateway-boundary.md.
EXCEPTIONS = {
    ('backend/routers/desktop_realtime.py', '<module>', 'api.openai.com'): 1,
    ('backend/routers/desktop_realtime.py', 'mint_session', 'OpenAI URL _OPENAI_CLIENT_SECRETS_URL'): 1,
    ('backend/routers/desktop_tts_updates.py', '<module>', 'api.openai.com'): 1,
    ('backend/routers/desktop_tts_updates.py', '_openai_tts', 'OpenAI URL _OPENAI_TTS_URL'): 1,
    ('backend/routers/omni_relay.py', '<module>', 'api.openai.com'): 1,
    ('backend/routers/omni_relay.py', '_upstream', 'OpenAI URL OPENAI_URL'): 1,
    ('backend/scripts/finops/vendor/openai_admin.py', '<module>', 'api.openai.com'): 1,
    ('backend/scripts/finops/vendor/openai_admin.py', 'api_get', 'OpenAI URL BASE_URL'): 1,
    ('backend/scripts/rag/_shared.py', '<module>', 'langchain_openai.OpenAIEmbeddings'): 1,
    (
        'backend/scripts/smoke-llm-gateway-openai-schemas.py',
        'main',
        'llm_gateway.gateway.providers.OpenAICompatibleChatCompletionProvider',
    ): 1,
    ('backend/scripts/stt/h_brainstorming.py', 'execute', 'openai.OpenAI'): 1,
    (
        'backend/testing/finalization_replay/gateway_bridge.py',
        'gateway_bridge.serve',
        'llm_gateway.gateway.providers.OpenAICompatibleChatCompletionProvider',
    ): 1,
    (
        'backend/testing/replay_harness_llm_gateway_fake_upstream/oracle.py',
        '_run_gateway_oracle',
        'llm_gateway.gateway.providers.OpenAICompatibleChatCompletionProvider',
    ): 1,
    (
        'backend/testing/replay_harness_llm_streaming_wire_fidelity/oracle.py',
        'run_oracle',
        'llm_gateway.gateway.providers.OpenAICompatibleChatCompletionProvider',
    ): 1,
    ('backend/tests/eval/test_proactive_tools_eval.py', '<module>', 'langchain_openai.ChatOpenAI'): 2,
    ('backend/utils/conversations/processing_retry.py', '_provider_exception_types', 'openai'): 1,
    ('backend/utils/llm/clients.py', '_OpenAIEmbeddingsProxy._default_client', 'langchain_openai.OpenAIEmbeddings'): 1,
    ('backend/utils/llm/clients.py', '_OpenAIEmbeddingsProxy._resolve', 'langchain_openai.OpenAIEmbeddings'): 1,
    ('backend/utils/llm/clients.py', '_cached_openai_chat', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/clients.py', '_create_legacy_llm_mini', 'langchain_openai.ChatOpenAI'): 1,
    (
        'backend/utils/llm/clients.py',
        '_get_or_create_openai_llm',
        'utils.llm.providers.get_or_create_openai_compatible_llm',
    ): 1,
    (
        'backend/utils/llm/clients.py',
        '_get_or_create_openrouter_llm',
        'utils.llm.providers.get_or_create_openai_compatible_llm',
    ): 1,
    ('backend/utils/llm/clients.py', 'get_llm', 'utils.llm.providers.get_default_client'): 2,
    ('backend/utils/llm/clients.py', 'get_openai_chat', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/gateway_client.py', 'GatewayContextChatOpenAI', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/gateway_client.py', 'get_file_chat_gateway_async_client', 'openai.AsyncOpenAI'): 1,
    ('backend/utils/llm/gateway_client.py', 'get_file_chat_gateway_sync_client', 'openai.OpenAI'): 1,
    ('backend/utils/llm/providers.py', 'get_or_create_gemini_llm', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/providers.py', 'get_or_create_openai_compatible_llm', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/shaped_notes_transport.py', 'isolated_notes_model', 'langchain_openai.ChatOpenAI'): 1,
    ('backend/utils/llm/summary_embeddings.py', 'embed_query_once.request', 'openai.AsyncOpenAI'): 1,
    ('backend/utils/other/chat_file.py', 'FileChatTool._ask_files', '_get_sync_openai'): 2,
    ('backend/utils/other/chat_file.py', 'FileChatTool._ask_files_stream', '_get_async_openai'): 2,
    ('backend/utils/other/chat_file.py', 'FileChatTool._completion_messages', '_get_async_openai'): 1,
    ('backend/utils/other/chat_file.py', 'FileChatTool._completion_messages_sync', 'openai.files'): 1,
    ('backend/utils/other/chat_file.py', 'FileChatTool.cleanup', 'openai.files'): 1,
    ('backend/utils/other/chat_file.py', 'FileChatTool.upload', 'openai.files'): 1,
    ('backend/utils/other/chat_file.py', 'FileChatTool.upload_video', 'openai.files'): 1,
    ('backend/utils/other/chat_file.py', '_get_async_openai', 'openai.AsyncOpenAI'): 1,
    ('backend/utils/other/chat_file.py', '_get_sync_openai', 'openai'): 1,
    ('backend/utils/other/chat_file.py', 'download_owned_chat_file', '_get_sync_openai'): 1,
}


def dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = dotted_name(node.value)
        if parent:
            return f'{parent}.{node.attr}'
    return None


class OpenAISignals(ast.NodeVisitor):
    def __init__(self, tree):
        self.scope = []
        self.locations = defaultdict(list)
        self.imports = {}
        self.endpoint_names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split('.')[0]
                    if root in SDK_CLIENTS or alias.name in BACKEND_CLIENTS:
                        self.imports[alias.asname or root] = alias.name if alias.asname else root
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                root = node.module.split('.')[0]
                if root in SDK_CLIENTS or node.module in BACKEND_CLIENTS:
                    for alias in node.names:
                        module = node.module
                        if root == 'langchain_openai' and alias.name in SDK_CLIENTS[root]:
                            module = root
                        self.imports[alias.asname or alias.name] = f'{module}.{alias.name}'
        for statement in tree.body:
            if isinstance(statement, ast.Assign) and any(
                isinstance(node, ast.Constant) and isinstance(node.value, str) and OPENAI_HOST.search(node.value)
                for node in ast.walk(statement.value)
            ):
                self.endpoint_names.update(target.id for target in statement.targets if isinstance(target, ast.Name))
        self.visit(tree)

    def record(self, node, signal):
        key = ('.'.join(self.scope) or '<module>', signal)
        self.locations[key].append((node.lineno, node.col_offset))

    def visit_FunctionDef(self, node):
        self.scope.append(node.name)
        for field, value in ast.iter_fields(node):
            if field == 'returns':
                continue
            for child in value if isinstance(value, list) else (value,):
                if isinstance(child, ast.AST):
                    self.visit(child)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_arg(self, node):
        pass

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)

    def visit_ImportFrom(self, node):
        if node.level == 0 and node.module in SDK_CLIENTS and any(alias.name == '*' for alias in node.names):
            self.record(node, f'{node.module}.*')

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.inspect_reference(node, node.id)

    def visit_Attribute(self, node):
        name = dotted_name(node)
        if name:
            self.inspect_reference(node, name)
        else:
            self.generic_visit(node)

    def inspect_reference(self, node, name):
        head, *attrs = name.split('.')
        if head in self.endpoint_names:
            self.record(node, f'OpenAI URL {head}')
        if head in {'_get_async_openai', '_get_sync_openai'} and head not in self.imports:
            self.record(node, head)
        qualified = '.'.join([self.imports.get(head, head), *attrs])
        root, _, member = qualified.partition('.')
        first = member.split('.')[0]
        if root in SDK_CLIENTS and (
            not first or first in SDK_CLIENTS[root] or (root == 'openai' and first in SDK_RESOURCES)
        ):
            self.record(node, f'{root}.{first}' if first else root)
        for module, names in BACKEND_CLIENTS.items():
            prefix = f'{module}.'
            if qualified.startswith(prefix):
                member = qualified.removeprefix(prefix).split('.')[0]
                if member in names:
                    self.record(node, f'{prefix}{member}')

    def visit_Constant(self, node):
        if isinstance(node.value, str) and OPENAI_HOST.search(node.value):
            self.record(node, 'api.openai.com')


def source_paths():
    tracked = subprocess.check_output(
        ['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', 'backend', 'backend-go'],
        cwd=ROOT,
    ).decode()
    for path in sorted(set(tracked.split('\0'))):
        if path.startswith('backend/llm_gateway/') or (
            path.startswith('backend/tests/') and not path.startswith('backend/tests/eval/')
        ):
            continue
        if path.endswith('.py') or (path.endswith('.go') and not path.endswith('_test.go')):
            if (ROOT / path).is_file():
                yield path


def scan():
    found = {}
    for path in source_paths():
        source = (ROOT / path).read_text(encoding='utf-8')
        if path.endswith('.py'):
            if not any(token in source.lower() for token in ('openai', 'llm_mini', 'utils.llm')):
                continue
            for (scope, signal), locations in OpenAISignals(ast.parse(source, filename=path)).locations.items():
                found[path, scope, signal] = sorted(locations)
        else:
            for line_no, line in enumerate(source.splitlines(), 1):
                for label, pattern in [('api.openai.com', OPENAI_HOST), ('OpenAI SDK', GO_SDK)]:
                    for match in pattern.finditer(line):
                        found.setdefault((path, '<file>', label), []).append((line_no, match.start()))
    return found


def main():
    found = scan()
    problems = []
    for key, locations in found.items():
        path, scope, signal = key
        allowed = EXCEPTIONS.get(key, 0)
        if len(locations) > allowed:
            lines = ', '.join(str(line) for line, _ in locations)
            problems.append(f'{path}:{lines}: {scope} uses {signal} ({len(locations)} found, {allowed} allowed)')
    for (path, scope, signal), allowed in EXCEPTIONS.items():
        if len(found.get((path, scope, signal), [])) < allowed:
            problems.append(f'{path}: remove stale allowance for {scope} / {signal}')
    if problems:
        print('\n'.join(problems))
        print('Route new backend OpenAI traffic through llm_gateway.')
        return 1
    print('OpenAI gateway boundary passed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
