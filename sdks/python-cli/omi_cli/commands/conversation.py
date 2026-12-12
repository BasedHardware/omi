"""``omi conversation`` — captured & processed audio/text conversations."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

import typer
from rich.markup import escape

from omi_cli.client import path_segment
from omi_cli.datetime_options import ISO_DATETIME_FORMATS, as_utc
from omi_cli.errors import UsageError
from omi_cli.json_input import load_json_input
from omi_cli.models import CONVERSATION_TEXT_MAX_LENGTH, CONVERSATION_TITLE_MAX_LENGTH, ConversationTextSource
from omi_cli.output import shorten

if TYPE_CHECKING:
    from omi_cli.main import AppContext


app = typer.Typer(no_args_is_help=True)


def _ctx(typer_ctx: typer.Context) -> "AppContext":
    obj = typer_ctx.obj
    if obj is None:  # pragma: no cover
        raise RuntimeError("AppContext not initialized")
    return obj  # type: ignore[no-any-return]


def _probe(check: Callable[[], bool]) -> bool:
    """A best-effort ``Path.is_*`` that never turns a read error into a new one."""
    try:
        return bool(check())
    except OSError:
        return False


def _check_datetime_range(started_at: Optional[datetime], finished_at: Optional[datetime]) -> None:
    # The server starts a conversation now when --started-at is omitted, so a past
    # --finished-at alone is always a 422 that still spends an hourly write.
    start = as_utc(started_at) if started_at is not None else datetime.now(timezone.utc)
    if finished_at is not None and start > as_utc(finished_at):
        raise UsageError(
            message="Invalid datetime range",
            detail=(
                "--started-at cannot be after --finished-at."
                if started_at is not None
                else "--finished-at cannot be in the past without --started-at, which defaults to now."
            ),
        )


_LIST_COLUMNS = ["id", "title", "category", "started_at", "source"]


@app.command("list", help="List conversations.")
def list_conversations(
    typer_ctx: typer.Context,
    limit: int = typer.Option(25, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
    start_date: Optional[datetime] = typer.Option(
        None, "--start-date", formats=ISO_DATETIME_FORMATS, help="ISO datetime lower bound."
    ),
    end_date: Optional[datetime] = typer.Option(
        None, "--end-date", formats=ISO_DATETIME_FORMATS, help="ISO datetime upper bound."
    ),
    categories: Optional[str] = typer.Option(None, "--categories", help="Comma-separated category filter."),
    include_transcript: bool = typer.Option(False, "--include-transcript", help="Include transcript_segments."),
    folder_id: Optional[str] = typer.Option(None, "--folder-id", help="Only show conversations in this folder."),
    starred: Optional[bool] = typer.Option(None, "--starred/--not-starred", help="Filter by starred status."),
) -> None:
    if start_date is not None and end_date is not None and as_utc(start_date) > as_utc(end_date):
        raise UsageError(
            message="Invalid date filter range",
            detail="--start-date cannot be after --end-date.",
        )
    server_page_size = 200
    ctx = _ctx(typer_ctx)
    if folder_id is not None and not folder_id.strip():
        raise UsageError(message="Invalid folder ID", detail="--folder-id must not be empty.")

    def request_params(page_limit: int, page_offset: int) -> dict[str, object]:
        return {
            "limit": page_limit,
            "offset": page_offset,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "categories": categories,
            "include_transcript": include_transcript,
            "folder_id": folder_id,
            "starred": starred,
        }

    with ctx.make_client() as client:
        if limit <= server_page_size:
            items = client.get(
                "/v1/dev/user/conversations",
                params=request_params(limit, offset),
            )
        else:
            items = []
            current_offset = offset
            while len(items) < limit:
                batch_limit = min(limit - len(items), server_page_size)
                page = client.get(
                    "/v1/dev/user/conversations",
                    params=request_params(batch_limit, current_offset),
                )
                if not page:
                    break
                items.extend(page)
                current_offset += batch_limit
            if len(items) > limit:
                items = items[:limit]
    if ctx.renderer.json_mode:
        ctx.renderer.emit(items)
        return
    rows = []
    for c in items or []:
        structured = c.get("structured") or {}
        rows.append(
            {
                "id": c.get("id"),
                "title": shorten(structured.get("title"), 50),
                "category": structured.get("category"),
                "started_at": c.get("started_at"),
                "source": c.get("source"),
            }
        )
    ctx.renderer.emit(rows, columns=_LIST_COLUMNS, title=f"conversations (limit={limit})")


@app.command("get", help="Fetch a single conversation by ID.")
def get_conversation(
    typer_ctx: typer.Context,
    conversation_id: str = typer.Argument(..., help="Conversation ID."),
    include_transcript: bool = typer.Option(False, "--include-transcript"),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        result = client.get(
            f"/v1/dev/user/conversations/{path_segment(conversation_id)}",
            params={"include_transcript": include_transcript},
        )
    ctx.renderer.emit(result, title="conversation")


@app.command("create", help="Create a conversation from raw text.")
def create_conversation(
    typer_ctx: typer.Context,
    text: Optional[str] = typer.Option(None, "--text", help="Text body. Use '-' to read from stdin."),
    text_source: ConversationTextSource = typer.Option(
        ConversationTextSource.other_text,
        "--text-source",
        help="Source type. One of audio_transcript, message, other_text.",
    ),
    text_source_spec: Optional[str] = typer.Option(None, "--text-source-spec", help="e.g. 'email', 'slack'."),
    started_at: Optional[datetime] = typer.Option(
        None, "--started-at", formats=ISO_DATETIME_FORMATS, help="ISO datetime."
    ),
    finished_at: Optional[datetime] = typer.Option(
        None, "--finished-at", formats=ISO_DATETIME_FORMATS, help="ISO datetime."
    ),
    language: str = typer.Option("en", "--language", help="ISO 639-1 code."),
) -> None:
    ctx = _ctx(typer_ctx)

    if text is None or text == "-":
        if sys.stdin.isatty():
            raise UsageError(
                message="No --text provided",
                detail="Pass --text 'your text' or pipe content via stdin and use --text -.",
            )
        text = sys.stdin.read()

    cleaned_text = text.strip()
    if not cleaned_text:
        raise UsageError(
            message="Empty text",
            detail="Conversation text cannot be empty or whitespace.",
        )
    if len(cleaned_text) > CONVERSATION_TEXT_MAX_LENGTH:
        # Sending it anyway spends one of the 25 hourly conversation writes on
        # a request the server can only reject.
        raise UsageError(
            message="Text too long",
            detail=(
                f"Conversation text is limited to {CONVERSATION_TEXT_MAX_LENGTH:,} characters; "
                f"got {len(cleaned_text):,}."
            ),
        )

    cleaned_lang = language.strip()
    if not cleaned_lang:
        raise UsageError(
            message="Invalid language",
            detail="Language code cannot be empty.",
        )

    body: dict[str, object] = {
        "text": cleaned_text,
        "text_source": text_source.value,
        "language": cleaned_lang,
    }
    if text_source_spec is not None:
        body["text_source_spec"] = text_source_spec
    _check_datetime_range(started_at, finished_at)
    if started_at is not None:
        body["started_at"] = started_at.isoformat()
    if finished_at is not None:
        body["finished_at"] = finished_at.isoformat()

    with ctx.make_client() as client:
        result = client.post("/v1/dev/user/conversations", json_body=body)
    ctx.renderer.success(
        f"Conversation queued: [bold]{escape(str(result.get('id')))}[/bold] (status={escape(str(result.get('status')))})"
    )
    ctx.renderer.emit(result)


@app.command("from-segments", help="Create a conversation from structured transcript segments (JSON file).")
def from_segments(
    typer_ctx: typer.Context,
    segments_file: Path = typer.Argument(..., help="Path to a JSON file containing 'transcript_segments'."),
    source: Optional[str] = typer.Option(None, "--source", help="Conversation source (e.g. omi, friend, phone)."),
    started_at: Optional[datetime] = typer.Option(None, "--started-at", formats=ISO_DATETIME_FORMATS),
    finished_at: Optional[datetime] = typer.Option(None, "--finished-at", formats=ISO_DATETIME_FORMATS),
    language: str = typer.Option("en", "--language"),
) -> None:
    ctx = _ctx(typer_ctx)
    cleaned_lang = language.strip()
    if not cleaned_lang:
        raise UsageError(
            message="Invalid language",
            detail="Language code cannot be empty.",
        )
    # Open directly. ``Path.exists()`` re-raises ``PermissionError`` (an
    # unsearchable parent) and swallows ``ENOTDIR`` as "missing", so a stat
    # pre-check either escapes as an unexpected error or hides the real one.
    try:
        data = segments_file.read_bytes()
    except IsADirectoryError as exc:
        raise UsageError(
            message=f"Expected a file, but found a directory: {segments_file}",
            detail="Provide the path to a JSON file containing transcript_segments.",
        ) from exc
    except FileNotFoundError as exc:
        # Windows reports a path under a regular file as not found (POSIX: ENOTDIR).
        # Win32 collapses `..` before the filesystem sees it (except for \\?\ and
        # \\.\ paths), so walk the path the OS actually resolved.
        raw = str(segments_file)
        resolved = segments_file if raw.startswith(("\\\\?\\", "\\\\.\\")) else Path(os.path.normpath(raw))
        blocker = next((parent for parent in resolved.parents if _probe(parent.is_file)), None)
        if blocker is not None:
            raise UsageError(
                message=f"Cannot read file {segments_file}", detail=f"Not a directory: {blocker}"
            ) from exc
        raise UsageError(message=f"File not found: {segments_file}") from exc
    except OSError as exc:
        # Windows opens a directory as PermissionError, not IsADirectoryError.
        if _probe(segments_file.is_dir):
            raise UsageError(
                message=f"Expected a file, but found a directory: {segments_file}",
                detail="Provide the path to a JSON file containing transcript_segments.",
            ) from exc
        raise UsageError(message=f"Cannot read file {segments_file}", detail=str(exc)) from exc

    try:
        payload = load_json_input(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise UsageError(message=f"Invalid JSON in {segments_file}", detail=str(exc))

    segments = payload.get("transcript_segments") if isinstance(payload, dict) else payload
    if not isinstance(segments, list):
        raise UsageError(
            message="JSON must be a list, or an object with 'transcript_segments' key",
            detail="Each segment needs at least 'text', 'start', 'end'.",
        )

    body: dict[str, object] = {"transcript_segments": segments, "language": cleaned_lang}
    if source is not None:
        body["source"] = source
    _check_datetime_range(started_at, finished_at)
    # Unlike POST /conversations, which reads an offset-free timestamp as UTC,
    # from-segments rejects it with a 422. Send naive input (including date-only
    # values) on that same UTC axis so both create commands accept it alike.
    if started_at is not None:
        body["started_at"] = (as_utc(started_at) if started_at.tzinfo is None else started_at).isoformat()
    if finished_at is not None:
        body["finished_at"] = (as_utc(finished_at) if finished_at.tzinfo is None else finished_at).isoformat()

    with ctx.make_client() as client:
        result = client.post("/v1/dev/user/conversations/from-segments", json_body=body)
    ctx.renderer.success(f"Conversation queued: [bold]{escape(str(result.get('id')))}[/bold]")
    ctx.renderer.emit(result)


@app.command("update", help="Update conversation title or discard status.")
def update_conversation(
    typer_ctx: typer.Context,
    conversation_id: str = typer.Argument(..., help="Conversation ID."),
    title: Optional[str] = typer.Option(None, "--title"),
    discarded: Optional[bool] = typer.Option(None, "--discarded/--no-discarded"),
) -> None:
    ctx = _ctx(typer_ctx)
    body: dict[str, object] = {}
    if title is not None:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise UsageError(message="Invalid title", detail="Title cannot be empty or whitespace.")
        if len(cleaned_title) > CONVERSATION_TITLE_MAX_LENGTH:
            raise UsageError(
                message="Title too long",
                detail=(
                    f"Conversation titles are limited to {CONVERSATION_TITLE_MAX_LENGTH} characters; "
                    f"got {len(cleaned_title)}."
                ),
            )
        body["title"] = cleaned_title
    if discarded is not None:
        body["discarded"] = discarded
    if not body:
        raise UsageError(message="No fields to update", detail="Provide --title or --discarded/--no-discarded.")
    with ctx.make_client() as client:
        result = client.patch(f"/v1/dev/user/conversations/{path_segment(conversation_id)}", json_body=body)
    ctx.renderer.success(f"Updated conversation [bold]{escape(conversation_id)}[/bold].")
    ctx.renderer.emit(result)


@app.command("delete", help="Delete a conversation by ID.")
def delete_conversation(
    typer_ctx: typer.Context,
    conversation_id: str = typer.Argument(..., help="Conversation ID."),
    confirm: bool = typer.Option(False, "--yes", "-y"),
) -> None:
    ctx = _ctx(typer_ctx)
    if not confirm:
        typer.confirm(f"Delete conversation {conversation_id}?", abort=True, err=ctx.renderer.json_mode)
    with ctx.make_client() as client:
        result = client.delete(f"/v1/dev/user/conversations/{path_segment(conversation_id)}")
    if ctx.renderer.json_mode:
        ctx.renderer.emit(result)
    ctx.renderer.success(f"Deleted conversation [bold]{escape(conversation_id)}[/bold].")
