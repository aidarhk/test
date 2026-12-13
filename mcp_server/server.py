from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastmcp import FastMCP


mcp = FastMCP("Windows File Manager")

ROOT = Path(
    os.getenv(
        "MCP_FILES_ROOT",
        str(Path.home() / "Documents" / "MCP_Files"),
    )
).expanduser().resolve()

MAX_SEARCH_RESULTS = max(1, int(os.getenv("MAX_SEARCH_RESULTS", "200")))
MAX_TEXT_FILE_SIZE = max(1, int(os.getenv("MAX_TEXT_FILE_SIZE", "1000000")))

ROOT.mkdir(parents=True, exist_ok=True)


def safe_path(relative_path: str) -> Path:
    """Resolve a path and ensure it stays inside the configured workspace."""
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("Path cannot be empty")

    candidate = (ROOT / relative_path).resolve()

    try:
        candidate.relative_to(ROOT)
    except ValueError as exc:
        raise ValueError("Access outside the allowed directory") from exc

    return candidate


@mcp.tool
def list_files(relative_path: str = ".") -> list[dict]:
    """List files and folders in a directory inside the workspace."""
    folder = safe_path(relative_path)

    if not folder.is_dir():
        raise ValueError("Directory not found")

    result = []

    for item in sorted(folder.iterdir(), key=lambda entry: entry.name.lower()):
        if item.is_symlink():
            continue

        result.append(
            {
                "name": item.name,
                "type": "folder" if item.is_dir() else "file",
                "size": item.stat().st_size if item.is_file() else None,
            }
        )

    return result


@mcp.tool
def search_files(query: str) -> list[str]:
    """Search files by part of their name recursively. Example: report or .pdf."""
    if not query or not query.strip():
        raise ValueError("Search query cannot be empty")

    results = []

    for item in ROOT.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue

        try:
            relative_path = item.relative_to(ROOT)
            safe_path(str(relative_path))
        except (ValueError, OSError):
            continue

        if query.casefold() in item.name.casefold():
            results.append(str(relative_path))

            if len(results) >= MAX_SEARCH_RESULTS:
                break

    return results


@mcp.tool
def read_text_file(relative_path: str) -> str:
    """Read a UTF-8 text file. Files larger than the configured limit are rejected."""
    path = safe_path(relative_path)

    if path.is_symlink() or not path.is_file():
        raise ValueError("File not found")

    if path.stat().st_size > MAX_TEXT_FILE_SIZE:
        raise ValueError("File is too large")

    return path.read_text(encoding="utf-8")


@mcp.tool
def create_text_file(relative_path: str, content: str) -> str:
    """Create a new UTF-8 text file. Existing files are never overwritten."""
    path = safe_path(relative_path)

    if path.exists():
        raise FileExistsError("File already exists")

    path.parent.mkdir(parents=True, exist_ok=True)

    # Re-check after creating parent directories.
    path = safe_path(relative_path)

    with path.open("x", encoding="utf-8") as file:
        file.write(content)

    return f"Created: {relative_path}"


@mcp.tool
def create_directory(relative_path: str) -> str:
    """Create a directory inside the workspace."""
    path = safe_path(relative_path)
    path.mkdir(parents=True, exist_ok=True)
    return f"Created directory: {relative_path}"


@mcp.tool
def move_file(source: str, destination: str) -> str:
    """Move a file to another location inside the workspace."""
    src = safe_path(source)
    dst = safe_path(destination)

    if src.is_symlink() or not src.is_file():
        raise ValueError("Source file not found")

    if dst.exists():
        raise FileExistsError("Destination already exists")

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst = safe_path(destination)

    shutil.move(str(src), str(dst))
    return f"Moved {source} to {destination}"


@mcp.tool
def rename_file(relative_path: str, new_name: str) -> str:
    """Rename a file without overwriting an existing file."""
    src = safe_path(relative_path)

    if src.is_symlink() or not src.is_file():
        raise ValueError("File not found")

    if not new_name or Path(new_name).name != new_name or new_name in {".", ".."}:
        raise ValueError("Invalid filename")

    dst = safe_path(str(src.parent.relative_to(ROOT) / new_name))

    if dst.exists():
        raise FileExistsError("Destination already exists")

    src.rename(dst)
    return f"Renamed to {new_name}"


if __name__ == "__main__":
    # FastMCP uses stdio by default; the MCP client starts this process.
    mcp.run()
