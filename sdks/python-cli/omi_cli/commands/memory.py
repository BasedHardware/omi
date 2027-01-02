"""``omi memory`` — facts and learnings about the user."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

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


def _read_memory_file(path: Path) -> str:
    """Read UTF-8 memory content from a file, mapping failures to UsageError.

    ``utf-8-sig`` drops the BOM that some Windows editors write, so it never
    becomes part of the stored memory.
    """
    try:
        content = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise UsageError(
            message=f"Memory file not found: {path}",
            detail="Check the path and try again.",
        ) from None
    except IsADirectoryError:
        raise UsageError(message=f"Memory file is a directory: {path}") from None
    except UnicodeDecodeError:
        raise UsageError(
            message=f"Memory file is not valid UTF-8: {path}",
            detail="Encode the file as UTF-8 and try again.",
        ) from None
    except OSError:
        raise UsageError(
            message=f"Cannot read memory file: {path}",
            detail="Check permissions and try again.",
        ) from None
    if not content.strip():
        raise UsageError(
            message="Memory file is empty",
            detail="Provide a file with non-empty text.",
        )
    return content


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
        item = client.find_by_id(
            "/v1/dev/user/memories", memory_id, "Memory", page_size=100, max_pages=50
        )
    ctx.renderer.emit(item, title="memory")


@app.command("create", help="Create a new memory.")
def create_memory(
    typer_ctx: typer.Context,
    content: Optional[str] = typer.Argument(None, help="Memory content (1-500 chars)."),
    file_path: Optional[Path] = typer.Option(None, "--file", help="Read memory content from a UTF-8 file."),
    category: Optional[MemoryCategory] = typer.Option(None, "--category", help="Category. Auto-detected if omitted."),
    visibility: MemoryVisibility = typer.Option(MemoryVisibility.private, "--visibility", help="public or private."),
    tag: list[str] = typer.Option([], "--tag", help="Tag (repeat for multiple)."),
) -> None:
    ctx = _ctx(typer_ctx)
    if (content is None) == (file_path is None):
        raise UsageError(
            message="Provide exactly one of memory content or --file",
            detail="Pass text as the positional argument or use --file PATH, not both.",
        )
    if file_path is not None:
        content = _read_memory_file(file_path)
    assert content is not None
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
