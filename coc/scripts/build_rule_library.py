#!/usr/bin/env python3
"""Build a page-marked private CoC 7e rule library from the user's ZIP."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import tempfile
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from console_io import safe_print
from runtime_paths import get_coc_root

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RULE_LIBRARY_SOURCE = REPOSITORY_ROOT / "plugins" / "context_engine" / "coc_frame" / "rule_library.py"
_spec = importlib.util.spec_from_file_location("_coc_rule_library_contract", RULE_LIBRARY_SOURCE)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"cannot load rule source contract: {RULE_LIBRARY_SOURCE}")
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
RULE_SOURCE_IDS = _module.RULE_SOURCE_IDS


@dataclass(frozen=True)
class Chapter:
    source_id: str
    number: int
    title: str
    start: int
    end: int


BOOKS = {
    "keeper": {
        "match": "守秘人规则书", "title": "克苏鲁的呼唤第七版守秘人规则书",
        "chapters": [
            Chapter("keeper-01-introduction", 1, "介绍", 8, 15), Chapter("keeper-02-mythos", 2, "洛夫克拉夫特与克苏鲁神话", 16, 23),
            Chapter("keeper-03-character-creation", 3, "角色创建", 24, 43), Chapter("keeper-04-skills", 4, "技能", 44, 71),
            Chapter("keeper-05-game-system", 5, "游戏系统", 72, 85), Chapter("keeper-06-combat", 6, "战斗", 86, 111),
            Chapter("keeper-07-chase", 7, "追逐", 112, 129), Chapter("keeper-08-sanity", 8, "理智", 130, 143),
            Chapter("keeper-09-magic", 9, "魔法", 144, 153), Chapter("keeper-10-keeper", 10, "守秘人", 154, 189),
            Chapter("keeper-11-tomes", 11, "典籍", 190, 205), Chapter("keeper-12-spells", 12, "法术", 206, 231),
            Chapter("keeper-13-alien-technology", 13, "异星科技", 232, 239), Chapter("keeper-14-monsters", 14, "怪物", 240, 313),
            Chapter("keeper-15-scenarios", 15, "场景", 314, 355), Chapter("keeper-16-appendices", 16, "附录", 356, 400),
        ],
    },
    "investigator": {
        "match": "调查员手册", "title": "克苏鲁的呼唤第七版调查员手册",
        "chapters": [
            Chapter("investigator-01-introduction", 1, "介绍", 5, 8), Chapter("investigator-02-dunwich", 2, "敦威治", 9, 9),
            Chapter("investigator-03-character-creation", 3, "创建调查员", 10, 14), Chapter("investigator-04-occupations", 4, "职业", 15, 52),
            Chapter("investigator-05-skills", 5, "技能", 53, 57), Chapter("investigator-06-organizations", 6, "组织", 58, 77),
            Chapter("investigator-07-careers", 7, "职业生涯", 78, 90), Chapter("investigator-08-roaring-twenties", 8, "咆哮的二十年代", 91, 121),
            Chapter("investigator-09-player-advice", 9, "玩家建议", 122, 135), Chapter("investigator-10-reference", 10, "参考附录", 136, 186),
        ],
    },
    "quickstart": {
        "match": "快速入门", "title": "克苏鲁的呼唤第七版快速入门手册",
        "chapters": [
            Chapter("quickstart-01-overview", 1, "什么是克苏鲁的呼唤", 4, 6), Chapter("quickstart-02-character-creation", 2, "创建调查员", 7, 14),
            Chapter("quickstart-03-game-system", 3, "游戏系统", 15, 16), Chapter("quickstart-04-sanity", 4, "理智", 17, 18),
            Chapter("quickstart-05-combat", 5, "战斗", 19, 20), Chapter("quickstart-06-health", 6, "健康与伤害", 21, 22),
            Chapter("quickstart-07-rewards", 7, "奖励与后续", 23, 25),
        ],
    },
}


def _extract_pages(data: bytes) -> list[str]:
    try:
        import fitz
    except ImportError:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("需要 PyMuPDF，或安装 pypdf 作为提取后备") from exc
        return [(page.extract_text() or "") for page in PdfReader(BytesIO(data)).pages]
    with fitz.open(stream=data, filetype="pdf") as document:
        return [page.get_text() for page in document]


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".rules.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text.rstrip() + "\n"); handle.flush(); os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def build(archive_path: Path, coc_root: Path, *, check: bool = False) -> dict[str, object]:
    archive_path = archive_path.resolve()
    if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
        raise ValueError(f"不是有效 ZIP: {archive_path}")
    output = coc_root.resolve() / "build" / "rules" / "coc7e"
    archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if check:
        manifest_path = output / "manifest.json"
        if not manifest_path.is_file(): return {"ok": False, "reason": "manifest missing"}
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        missing = [source_id for source_id, row in (manifest.get("sources") or {}).items() if not (output / row.get("path", "")).is_file()]
        ok = manifest.get("archive_sha256") == archive_sha and set(manifest.get("sources") or {}) == set(RULE_SOURCE_IDS) and not missing
        return {"ok": ok, "missing": missing, "archive_sha256": archive_sha}
    sources: dict[str, object] = {}
    books_manifest: dict[str, object] = {}
    built_files: set[Path] = set()
    with zipfile.ZipFile(archive_path) as archive:
        names = [name for name in archive.namelist() if name.casefold().endswith(".pdf")]
        for book_id, spec in BOOKS.items():
            matches = [name for name in names if str(spec["match"]) in name]
            if len(matches) != 1: raise ValueError(f"无法唯一定位 {book_id} PDF: {matches}")
            name = matches[0]; data = archive.read(name); pages = _extract_pages(data)
            pdf_sha = hashlib.sha256(data).hexdigest()
            books_manifest[book_id] = {"title": spec["title"], "zip_member": name, "sha256": pdf_sha, "page_count": len(pages)}
            for chapter in spec["chapters"]:
                if chapter.end > len(pages): raise ValueError(f"{chapter.source_id} 页码超出 PDF")
                relative = Path(book_id) / f"{chapter.number:02d}-{chapter.title}.txt"
                body = "\n".join(f"@@pdf_p{number}@@\n{pages[number - 1]}" for number in range(chapter.start, chapter.end + 1))
                _write_text(output / relative, body)
                built_files.add((output / relative).resolve())
                sources[chapter.source_id] = {
                    "book_id": book_id, "book_title": spec["title"], "chapter_title": chapter.title,
                    "pdf_pages": {"start": chapter.start, "end": chapter.end}, "path": relative.as_posix(),
                    "source_pdf": name, "source_sha256": pdf_sha, "page_count": len(pages),
                }
    if set(sources) != set(RULE_SOURCE_IDS):
        raise ValueError("构建章节与公开 source_id 集合不一致")
    manifest = {"schema_version": 1, "library_id": "coc7e", "archive_name": archive_path.name, "archive_sha256": archive_sha, "books": books_manifest, "sources": sources}
    _write_text(output / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    # A successful rebuild is deterministic: remove only obsolete generated
    # chapter text files, never the source archive, PDF, or unrelated content.
    for stale in output.rglob("*.txt"):
        if stale.resolve() not in built_files:
            stale.unlink()
    return {"ok": True, "output": str(output), "sources": len(sources), "books": len(books_manifest)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("--root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = build(Path(args.archive), get_coc_root(args.root), check=args.check)
    safe_print(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
