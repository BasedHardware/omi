"""Typer entry point for omi-cli.

This is the root app — sub-commands are registered from :mod:`omi_cli.commands`.
The root callback parses global flags and stashes a request-scoped object on
``ctx.obj`` for sub-commands to consume.

Global flags:

* ``--json``         Emit machine-readable JSON to stdout. The agent contract.
* ``--profile NAME`` Use a specific profile from ``~/.omi/config.toml``.
* ``--api-base URL`` Override the API base URL (handy for staging/local).
* ``-v/--verbose``   Log HTTP traffic to stderr.
* ``--no-color``     Disable colored output (also honors ``NO_COLOR`` env var).
* ``--timeout SECONDS`` Per-operation HTTP timeout in seconds (default: 30). Applies to
  Developer API and local Desktop API requests; retries/backoff may exceed this limit.
"""

from __future__ import annotations

import codecs
import os
import sys
from dataclasses import dataclass, field
from typing import Mapping, Optional

import click
import httpx
import typer

from omi_cli import __version__
from omi_cli import config as cfg
from omi_cli.auth.api_key import validate_api_key_format
from omi_cli.client import OmiClient
from omi_cli.commands import action_item as action_item_cmd
from omi_cli.commands import app as app_cmd
from omi_cli.commands import auth as auth_cmd
from omi_cli.commands import chat as chat_cmd
from omi_cli.commands import config as config_cmd
from omi_cli.commands import conversation as conversation_cmd
from omi_cli.commands import goal as goal_cmd
from omi_cli.commands import local as local_cmd
from omi_cli.commands import memory as memory_cmd
from omi_cli.errors import CliError
from omi_cli.local_client import LocalOmiClient
from omi_cli.output import Renderer

_LAST_RENDERER: Optional[Renderer] = None

app = typer.Typer(
    name="omi",
    help=(
        "Omi command-line interface — talk to memories, conversations, "
        "action items, and goals from your terminal. Designed for humans and "
        "agents alike. See https://github.com/BasedHardware/omi for the source."
    ),
    no_args_is_help=True,
    add_completion=True,
    rich_markup_mode="rich",
)


@dataclass
class AppContext:
    """Per-invocation state attached to the Typer context (``ctx.obj``)."""

    profile_name: str
    api_base_override: Optional[str]
    renderer: Renderer
    verbose: bool
    timeout: Optional[float] = None
    _config: Optional[cfg.Config] = field(default=None, init=False)

    def load_config(self) -> cfg.Config:
        if self._config is None:
            self._config = cfg.load()
        return self._config

    def reload_config(self) -> cfg.Config:
        self._config = cfg.load()
        return self._config

    def get_profile(self) -> cfg.Profile:
        config = self.load_config()
        profile = config.get_profile(self.profile_name)
        if self.api_base_override:
            profile.api_base = self.api_base_override
        env_base = os.environ.get(cfg.ENV_API_BASE)
        if env_base and not self.api_base_override:
            profile.api_base = env_base
        return profile

    def httpx_timeout(self) -> Optional[httpx.Timeout]:
        """Per-operation timeout from ``--timeout``, or None for the client default."""
        if self.timeout is None:
            return None
        return httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))

    def make_client(self) -> OmiClient:
        profile = self.get_profile()
        # --api-base, $OMI_API_BASE and configs saved before `config set` checked URLs reach here
        # unchecked; httpx would report a bad one as a network failure (or "outcome unknown").
        profile.api_base = config_cmd.validated_url("api_base", profile.api_base)
        # Apply the per-command key only to cloud API requests. Saved-profile
        # management uses its own credentials.
        env_key = os.environ.get(cfg.ENV_API_KEY)
        if env_key:
            profile.api_key = validate_api_key_format(env_key)
            profile.auth_method = "api_key"
        return OmiClient(profile, verbose=self.verbose, timeout=self.httpx_timeout())

    def make_local_client(self) -> LocalOmiClient:
        profile = self.get_profile()
        local_api_url = os.environ.get(cfg.ENV_LOCAL_API_URL) or profile.local_api_url
        local_token = os.environ.get(cfg.ENV_LOCAL_TOKEN) or profile.local_token
        return LocalOmiClient(
            api_url=local_api_url or "",
            token=local_token or "",
            timeout=self.httpx_timeout(),
            verbose=self.verbose,
        )


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"omi-cli {__version__}")
        raise typer.Exit(code=0)


def _profile_completion(incomplete: str) -> list[str]:
    """Return configured profile names matching the partially typed value."""
    return [name for name in cfg.load().list_profiles() if name.startswith(incomplete)]


@app.callback()
def _root(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Emit JSON to stdout (machine-readable, agent-friendly)."),
    profile: Optional[str] = typer.Option(
        None,
        "--profile",
        "-p",
        help="Profile to use from ~/.omi/config.toml. Falls back to $OMI_PROFILE then 'default'.",
        autocompletion=_profile_completion,
    ),
    api_base: Optional[str] = typer.Option(
        None,
        "--api-base",
        help="Override the API base URL (default: https://api.omi.me).",
        envvar=cfg.ENV_API_BASE,
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Log HTTP traffic to stderr."),
    no_color: bool = typer.Option(False, "--no-color", help="Disable color output (also honors $NO_COLOR)."),
    timeout: Optional[float] = typer.Option(
        None,
        "--timeout",
        help="Per-operation HTTP timeout in seconds (default: 30). Applies to Developer API and local Desktop API requests; retries/backoff may exceed this limit.",
        min=0.001,
        max=600.0,
    ),
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show omi-cli version and exit.",
    ),
) -> None:
    """Root callback: parse global flags, build per-invocation context."""
    config = cfg.load()
    profile_name = cfg.resolve_profile_name(profile, config)

    renderer = Renderer(json_mode=json_output, no_color=no_color, verbose=verbose)
    global _LAST_RENDERER
    _LAST_RENDERER = renderer
    ctx.obj = AppContext(
        profile_name=profile_name,
        api_base_override=api_base,
        renderer=renderer,
        verbose=verbose,
        timeout=timeout,
    )


@app.command(help="Print the omi-cli version.")
def version(typer_ctx: typer.Context) -> None:
    ctx: AppContext = typer_ctx.obj
    if ctx.renderer.json_mode:
        ctx.renderer.emit({"version": __version__})
    else:
        typer.echo(f"omi-cli {__version__}")


@app.command(help="Ask a natural-language question, answered from your own Omi conversations.")
def ask(
    typer_ctx: typer.Context,
    question: str = typer.Argument(..., help='Your question, e.g. "what did I decide about pricing last week?"'),
    limit: int = typer.Option(5, "--limit", min=1, max=10, help="How many conversations to ground the answer on."),
    timezone: str = typer.Option("UTC", "--timezone", help="IANA timezone for resolving relative dates."),
) -> None:
    ctx: AppContext = typer_ctx.obj
    with ctx.make_client() as client:
        result = client.post(
            "/v1/dev/user/ask",
            json_body={"question": question, "limit": limit, "timezone": timezone},
        )
    if ctx.renderer.json_mode:
        ctx.renderer.emit(result)
        return
    if not isinstance(result, Mapping):
        if result is not None:
            typer.echo(str(result))
        return

    answer = result.get("answer")
    if answer is not None:
        typer.echo(str(answer))

    raw_sources = result.get("sources")
    if isinstance(raw_sources, list) and raw_sources:
        rendered_sources: list[str] = []
        for s in raw_sources:
            if isinstance(s, Mapping):
                title = str(s.get("title") or "Untitled")
                created_at = s.get("created_at")
                source_id = s.get("id")
                created_part = f" ({created_at})" if created_at else ""
                id_part = f"  [{source_id}]" if source_id is not None else ""
                rendered_sources.append(f"  - {title}{created_part}{id_part}")
            elif isinstance(s, str) and s:
                rendered_sources.append(f"  - Untitled  [{s}]")
        if rendered_sources:
            typer.echo("\nSources:")
            for line in rendered_sources:
                typer.echo(line)


@app.command(help="Chat with Omi in your terminal, with streaming replies and shared history.")
def chat(
    typer_ctx: typer.Context,
    prompt: Optional[str] = typer.Argument(None, help="One message to send; omit for interactive chat."),
    history: bool = typer.Option(False, "--history", help="Show recent shared chat messages."),
    clear: bool = typer.Option(False, "--clear", help="Clear shared chat history across clients."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Confirm --clear without a prompt."),
    limit: int = typer.Option(20, "--limit", min=1, max=1000, help="Messages shown by --history or /history."),
) -> None:
    chat_cmd.run(typer_ctx.obj, prompt=prompt, history=history, clear=clear, yes=yes, limit=limit)


# ---------------------------------------------------------------------------
# Sub-command registration
# ---------------------------------------------------------------------------

app.add_typer(auth_cmd.app, name="auth", help="Manage authentication: login, logout, status.")
app.add_typer(config_cmd.app, name="config", help="View and modify CLI configuration / profiles.")
app.add_typer(memory_cmd.app, name="memory", help="Memories — facts and learnings about the user.")
app.add_typer(conversation_cmd.app, name="conversation", help="Conversations — captured & processed audio + text.")
app.add_typer(action_item_cmd.app, name="action-item", help="Action items — tasks and follow-ups.")
app.add_typer(goal_cmd.app, name="goal", help="Goals — tracked progress metrics.")
app.add_typer(local_cmd.app, name="local", help="Local Omi Desktop API tools.")
app.add_typer(app_cmd.app, name="app", help="Build and test Omi apps: webhook events, samples, local receiver.")


# ---------------------------------------------------------------------------
# Top-level error handler
# ---------------------------------------------------------------------------


def _exit_with_cli_error(error: CliError, renderer: Renderer) -> int:
    renderer.error(error.message, detail=error.detail, extra=error.extra)
    return error.exit_code


def main() -> None:
    """Module-level entry point that converts CliError into stable exit codes.

    We run Click in non-standalone mode so we can shape the exit codes ourselves.
    The exception ladder, in order of specificity:

    * :class:`CliError` (our own, subclass of ClickException) — already knows how
      to render via the active Renderer; just call ``show()`` and exit with its
      ``exit_code``.
    * Other :class:`click.ClickException` (e.g. ``NoSuchOption`` for a typo'd
      flag) — let Click's default ``show()`` print the friendly usage message,
      then exit with its built-in ``exit_code`` (typically 2 for Click usage).
    * :class:`typer.Exit` — Typer's "clean exit at this code", e.g. from
      ``--version``. Pass through.
    * KeyboardInterrupt / EOFError — Ctrl-C / Ctrl-D. Conventional 130.
    * :class:`click.Abort` — prompt interruption (subclasses RuntimeError, not
      KeyboardInterrupt, so it needs its own rung). Same "Aborted." + 130.
    * Anything else — last-chance handler. Print a clean line, exit 1.
    """
    global _LAST_RENDERER
    _LAST_RENDERER = None
    # Redirected output can use a legacy code page (cp1252 on Windows) that lacks some characters.
    if getattr(sys.stdout, "errors", None) in ("strict", "surrogateescape"):
        if codecs.lookup(sys.stdout.encoding).name != "utf-8":
            sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        app(standalone_mode=False)
    except CliError as exc:
        # If the error happens before the root callback ran, ``ctx.obj`` might
        # not exist — fall back to a default Renderer preserving --json.
        renderer = _LAST_RENDERER or Renderer(
            json_mode="--json" in sys.argv,
        )
        sys.exit(_exit_with_cli_error(exc, renderer))
    except click.ClickException as exc:
        # Click's own usage errors (unknown flag, missing argument, etc.).
        # In JSON mode, emit a structured JSON error object on stderr so
        # agents and scripts parsing stderr get valid JSON. In pretty mode,
        # let Click format it the way users expect. Preserve exit_code.
        renderer = _LAST_RENDERER or Renderer(
            json_mode="--json" in sys.argv,
        )
        if renderer.json_mode:
            message = exc.format_message() or "Usage error."
            renderer.error(message)
        else:
            exc.show()
        sys.exit(exc.exit_code)
    except typer.Exit as exc:
        sys.exit(exc.exit_code)
    except cfg.ConfigWriteRefused as exc:
        # A deliberate refusal to clobber a config that would not parse. It
        # reaches here from every write path (`config set`, `config profile
        # use/delete`, `local configure`, and the auth store), so catching it
        # once here beats eight call-site handlers that can drift apart.
        renderer = _LAST_RENDERER or Renderer(
            json_mode="--json" in sys.argv,
        )
        sys.exit(_exit_with_cli_error(CliError(message=str(exc)), renderer))
    except click.Abort:
        # Ctrl-C during an interactive prompt (Click raises click.Abort, which
        # subclasses RuntimeError — not KeyboardInterrupt — so it must be caught
        # explicitly, otherwise it falls through to the generic handler with an
        # empty str() and prints "unexpected error: ").
        sys.stderr.write("\nAborted.\n")
        sys.exit(130)
    except (KeyboardInterrupt, EOFError):
        sys.stderr.write("\nAborted.\n")
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001 — last-chance handler
        renderer = _LAST_RENDERER or Renderer(
            json_mode="--json" in sys.argv,
        )
        if renderer.json_mode:
            renderer.error(f"unexpected error: {exc}")
        else:
            sys.stderr.write(f"omi: unexpected error: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
