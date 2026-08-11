#!/usr/bin/env python3
"""Safely normalize a user-owned module ZIP under coc/mod/<module-id>."""
from __future__ import annotations

import argparse
import hashlib
import os
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from console_io import safe_print
from runtime_paths import get_coc_root, validate_component


def _safe_members(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    result: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
    seen: set[str] = set()
    for info in archive.infolist():
        raw = info.filename.replace("\\", "/")
        path = PurePosixPath(raw)
        windows_path = PureWindowsPath(raw)
        mode = info.external_attr >> 16
        if path.is_absolute() or windows_path.is_absolute() or windows_path.drive or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
            raise ValueError(f"unsafe ZIP member: {info.filename}")
        if stat.S_ISLNK(mode):
            raise ValueError(f"symbolic links are forbidden in module archives: {info.filename}")
        key = "/".join(path.parts).casefold()
        if key in seen:
            raise ValueError(f"duplicate ZIP member: {info.filename}")
        seen.add(key)
        if not info.is_dir():
            result.append((info, path))
    return result


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def import_archive(archive_path: Path, module_id: str, coc_root: Path, *, check: bool = False, force: bool = False) -> dict[str, object]:
    module_id = validate_component(module_id, "模组 ID")
    archive_path = archive_path.resolve()
    if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
        raise ValueError(f"不是有效 ZIP: {archive_path}")
    destination = (coc_root / "mod" / module_id).resolve()
    with zipfile.ZipFile(archive_path) as archive:
        members = _safe_members(archive)
        pdfs = [(info, path) for info, path in members if path.suffix.casefold() == ".pdf"]
        if len(pdfs) != 1:
            raise ValueError(f"模组 ZIP 必须恰好包含一个 PDF，实际为 {len(pdfs)}")
        planned: list[tuple[zipfile.ZipInfo, Path]] = []
        for info, relative in members:
            target_relative = Path(f"{module_id}.pdf") if relative.suffix.casefold() == ".pdf" else Path(*relative.parts)
            target = (destination / target_relative).resolve()
            try:
                target.relative_to(destination)
            except ValueError as exc:
                raise ValueError(f"ZIP member escapes module directory: {info.filename}") from exc
            planned.append((info, target))
        if check:
            missing = [str(path) for info, path in planned if not path.is_file() or _digest(path.read_bytes()) != _digest(archive.read(info))]
            return {"module_id": module_id, "destination": str(destination), "files": len(planned), "ok": not missing, "missing_or_changed": missing}
        for info, target in planned:
            data = archive.read(info)
            if target.is_file() and _digest(target.read_bytes()) != _digest(data) and not force:
                raise FileExistsError(f"目标文件内容不同；使用 --force 才能替换: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".module.", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data); handle.flush(); os.fsync(handle.fileno())
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary): os.unlink(temporary)
    return {"module_id": module_id, "destination": str(destination), "files": len(planned), "ok": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("--module-id", required=True)
    parser.add_argument("--root")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    result = import_archive(Path(args.archive), args.module_id, get_coc_root(args.root), check=args.check, force=args.force)
    safe_print(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
