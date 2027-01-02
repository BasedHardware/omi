"""``omi memory`` — facts and learnings about the user."""

import csv
import io
import json
import os
import sys
import tempfile
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import typer
from rich.markup import escape

from omi_cli.client import path_segment
from omi_cli.errors import UsageError
from omi_cli.models import MemoryCategory, MemoryVisibility
from omi_cli.output import shorten

if TYPE_CHECKING:
    from omi_cli.main import AppContext


app = typer.Typer(no_args_is_help=True)


def _ctx(typer_ctx: typer.Context) -> "AppContext":
    obj = typer_ctx.obj
    if obj is None:  # pragma: no cover
        raise RuntimeError("AppContext not initialized")
    return obj  # type: ignore[no-any-return]


_LIST_COLUMNS = ["id", "category", "visibility", "content", "tags", "created_at"]


@app.command("list", help="List memories.")
def list_memories(
    typer_ctx: typer.Context,
    limit: int = typer.Option(25, "--limit", min=1, max=200, help="Max items to return."),
    offset: int = typer.Option(0, "--offset", min=0, help="Pagination offset."),
    categories: Optional[str] = typer.Option(
        None,
        "--categories",
        help="Comma-separated category filter (e.g. 'work,skills').",
    ),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        items, unfinished = client.list_rows(
            "/v1/dev/user/memories",
            {"limit": limit, "offset": offset, "categories": categories},
        )
    if ctx.renderer.json_mode:
        ctx.renderer.emit(items)
        if unfinished:
            raise unfinished
        return
    rows = []
    for m in items or []:
        rows.append(
            {
                "id": m.get("id"),
                "category": m.get("category"),
                "visibility": m.get("visibility"),
                "content": shorten(m.get("content"), 60),
                "tags": ", ".join(m.get("tags") or []),
                "created_at": m.get("created_at"),
            }
        )
    ctx.renderer.emit(rows, columns=_LIST_COLUMNS, title=f"memories (limit={limit})")
    if unfinished:
        raise unfinished


@app.command("get", help="Fetch a single memory by ID.")
def get_memory(
    typer_ctx: typer.Context,
    memory_id: str = typer.Argument(..., help="Memory ID."),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        # The developer API rejects offset + limit above 5,000.
        item = client.find_by_id("/v1/dev/user/memories", memory_id, "Memory", page_size=100, max_pages=50)
    ctx.renderer.emit(item, title="memory")


@app.command("create", help="Create a new memory.")
def create_memory(
    typer_ctx: typer.Context,
    content: str = typer.Argument(..., help="Memory content (1-500 chars)."),
    category: Optional[MemoryCategory] = typer.Option(None, "--category", help="Category. Auto-detected if omitted."),
    visibility: MemoryVisibility = typer.Option(MemoryVisibility.private, "--visibility", help="public or private."),
    tag: list[str] = typer.Option([], "--tag", help="Tag (repeat for multiple)."),
) -> None:
    ctx = _ctx(typer_ctx)
    body: dict[str, object] = {"content": content, "visibility": visibility.value, "tags": tag}
    if category is not None:
        body["category"] = category.value
    with ctx.make_client() as client:
        result = client.post("/v1/dev/user/memories", json_body=body)
    ctx.renderer.success(f"Memory created: [bold]{escape(str(result.get('id')))}[/bold]")
    ctx.renderer.emit(result, title="memory")


@app.command("update", help="Update an existing memory.")
def update_memory(
    typer_ctx: typer.Context,
    memory_id: str = typer.Argument(..., help="Memory ID."),
    content: Optional[str] = typer.Option(None, "--content", help="New content."),
    category: Optional[MemoryCategory] = typer.Option(None, "--category", help="New category."),
    visibility: Optional[MemoryVisibility] = typer.Option(None, "--visibility", help="public or private."),
    tag: Optional[list[str]] = typer.Option(None, "--tag", help="Replace tags (repeat for multiple)."),
) -> None:
    ctx = _ctx(typer_ctx)
    body: dict[str, object] = {}
    if content is not None:
        body["content"] = content
    if category is not None:
        body["category"] = category.value
    if visibility is not None:
        body["visibility"] = visibility.value
    if tag is not None:
        body["tags"] = list(tag)
    if not body:
        raise UsageError(
            message="No fields to update", detail="Provide at least one of --content/--category/--visibility/--tag."
        )
    with ctx.make_client() as client:
        result = client.patch(f"/v1/dev/user/memories/{path_segment(memory_id)}", json_body=body)
    ctx.renderer.success(f"Memory updated: [bold]{escape(memory_id)}[/bold]")
    ctx.renderer.emit(result, title="memory")


@app.command("delete", help="Delete a memory by ID.")
def delete_memory(
    typer_ctx: typer.Context,
    memory_id: str = typer.Argument(..., help="Memory ID."),
    confirm: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    ctx = _ctx(typer_ctx)
    if not confirm:
        typer.confirm(f"Delete memory {memory_id}?", abort=True, err=ctx.renderer.json_mode)
    with ctx.make_client() as client:
        result = client.delete(f"/v1/dev/user/memories/{path_segment(memory_id)}")
    if ctx.renderer.json_mode:
        ctx.renderer.emit(result)
    ctx.renderer.success(f"Deleted memory [bold]{escape(memory_id)}[/bold].")


class ExportFormat(str, Enum):
    json = "json"
    csv = "csv"
    md = "md"
    markdown = "markdown"


def spreadsheet_text(value: Any) -> str:
    """Render one exported field as spreadsheet-safe text.

    Prefixes text starting with =, +, -, @, \\t, \\r, \\n with an apostrophe
    to prevent formula injection upon spreadsheet import.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def _memories_to_csv(items: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    # Prepend UTF-8 BOM so Excel/Sheets decode UTF-8 correctly
    output.write("\ufeff")
    fieldnames = ["id", "category", "visibility", "content", "tags", "created_at", "updated_at"]
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for item in items:
        if not isinstance(item, dict):
            continue
        row: dict[str, str] = {}
        for field in fieldnames:
            val = item.get(field)
            if field == "tags" and isinstance(val, list):
                val = ", ".join(str(t) for t in val)
            row[field] = spreadsheet_text(val)
        writer.writerow(row)
    return output.getvalue()


def _safe_inline_md(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).replace("\r", " ").replace("\n", " ").replace("`", "'")


def _memories_to_markdown(items: list[dict[str, Any]]) -> str:
    dict_items = [m for m in items if isinstance(m, dict)]
    lines = [
        "---",
        "type: omi-memories",
        f"total: {len(dict_items)}",
        "---",
        "",
        "# Memories Export",
        "",
    ]
    if not dict_items:
        lines.append("_No memories found._")
        return "\n".join(lines) + "\n"

    for m in dict_items:
        m_id = _safe_inline_md(m.get("id"), "unknown")
        cat = _safe_inline_md(m.get("category"), "uncategorized")
        vis = _safe_inline_md(m.get("visibility"), "private")
        raw_content = m.get("content", "")
        content = "" if raw_content is None else str(raw_content)
        created = _safe_inline_md(m.get("created_at"), "")
        raw_tags = m.get("tags")
        tags = [t for t in raw_tags if t is not None] if isinstance(raw_tags, list) else []
        tag_str = ", ".join(f"`#{_safe_inline_md(t)}`" for t in tags) if tags else ""

        lines.append(f"### Memory `{m_id}`")
        lines.append(f"- **Category:** {cat}")
        lines.append(f"- **Visibility:** {vis}")
        if created:
            lines.append(f"- **Created:** {created}")
        if tag_str:
            lines.append(f"- **Tags:** {tag_str}")
        lines.append("")
        lines.append(content)
        lines.append("")
    return "\n".join(lines)


def _write_text_atomic(path: Path, content: str) -> None:
    tmp_path: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            errors="replace",
            newline="",
            dir=path.parent,
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
        os.replace(tmp_path, path)
    except OSError as exc:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise UsageError(message=f"Could not write export to {path}: {exc}") from exc
    except BaseException:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


@app.command("export", help="Export memories to a file or stdout (JSON, CSV, Markdown).")
def export_memories(
    typer_ctx: typer.Context,
    format: ExportFormat = typer.Option(
        ExportFormat.json,
        "--format",
        "-f",
        help="Export format (json, csv, md, markdown).",
    ),
    output: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Output file path (prints to stdout if omitted).",
    ),
    categories: Optional[str] = typer.Option(
        None,
        "--categories",
        help="Comma-separated category filter (e.g. 'work,skills').",
    ),
) -> None:
    ctx = _ctx(typer_ctx)
    fmt = format.value
    if output is None and ctx.renderer.json_mode and fmt != "json":
        raise UsageError(message="Use --output with a non-JSON format in --json mode.")
    if output is not None and output.exists() and output.is_dir():
        raise UsageError(message=f"Output path is a directory: {output}")

    params: dict[str, Any] = {}
    if categories:
        params["categories"] = categories
    with ctx.make_client() as client:
        # The developer API rejects offset + limit above 5,000.
        items, unfinished = client.list_all_rows(
            "/v1/dev/user/memories",
            params=params,
            page_size=100,
            max_offset_limit=5000,
        )

    if fmt == "json":
        content = json.dumps(items, indent=2)
    elif fmt == "csv":
        content = _memories_to_csv(items)
    else:  # md or markdown
        content = _memories_to_markdown(items)

    if output is not None:
        _write_text_atomic(output, content)
        if unfinished is None:
            ctx.renderer.success(f"Exported {len(items)} memories to [bold]{escape(str(output))}[/bold]")
        else:
            ctx.renderer.warn(f"Exported {len(items)} memories (incomplete) to [bold]{escape(str(output))}[/bold]")
    else:
        if ctx.renderer.json_mode and fmt == "json":
            ctx.renderer.emit(items)
        else:
            out_text = content if content.endswith("\n") else content + "\n"
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
            sys.stdout.write(out_text.encode(encoding, errors="replace").decode(encoding))
            sys.stdout.flush()

    if unfinished:
        raise unfinished
