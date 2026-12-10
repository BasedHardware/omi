"""Use a local `claude` CLI (Claude Code, print mode) as the extractor's model, for runs without an API key.

The production messages are passed unchanged: the system message becomes the session system prompt and the user
message is sent on stdin. Tools, MCP servers and session persistence are off, and the process runs from an empty
temporary directory so no project instructions reach the model.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence


class ClaudeCliError(RuntimeError):
    pass


def _text(content: Any) -> str:
    if isinstance(content, list):
        return '\n'.join(str(part.get('text', '')) if isinstance(part, dict) else str(part) for part in content)
    return str(content)


def split_messages(messages: Sequence[Any]) -> tuple[str, str]:
    system: list[str] = []
    user: list[str] = []
    for message in messages:
        role = message.get('role') if isinstance(message, dict) else getattr(message, 'type', '')
        content = message.get('content') if isinstance(message, dict) else getattr(message, 'content', '')
        (system if role == 'system' else user).append(_text(content))
    if not user:
        raise ClaudeCliError('no_user_message')
    return '\n\n'.join(system), '\n\n'.join(user)


class ClaudeCli:
    def __init__(self, model: str = 'sonnet', *, executable: str | None = None, timeout: float = 300.0):
        self.model = model
        self.executable = executable or shutil.which('claude')
        self.timeout = timeout
        if not self.executable:
            raise ClaudeCliError('claude_cli_not_found')

    def command(self, system_file: Path) -> list[str]:
        return [
            str(self.executable),
            '--print',
            '--model',
            self.model,
            '--system-prompt-file',
            str(system_file),
            '--tools',
            '',
            '--strict-mcp-config',
            '--disable-slash-commands',
            '--no-session-persistence',
            '--output-format',
            'json',
        ]

    def invoke(self, messages: Sequence[Any]) -> str:
        system, user = split_messages(messages)
        with tempfile.TemporaryDirectory(prefix='memory-accuracy-') as workdir:
            system_file = Path(workdir) / 'system.txt'
            system_file.write_text(system, encoding='utf-8')
            completed = subprocess.run(
                self.command(system_file),
                input=user,
                capture_output=True,
                text=True,
                encoding='utf-8',
                cwd=workdir,
                timeout=self.timeout,
            )
        if completed.returncode != 0:
            raise ClaudeCliError(f'exit_{completed.returncode}: {completed.stderr.strip()[:200]}')
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ClaudeCliError('unparseable_cli_output') from exc
        if payload.get('is_error'):
            raise ClaudeCliError(f"cli_error: {str(payload.get('result'))[:200]}")
        return str(payload.get('result') or '')
