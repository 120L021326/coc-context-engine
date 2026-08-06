#!/usr/bin/env python3
"""Extract one DOCX or a module directory of DOCX files into UTF-8 text."""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from console_io import safe_print
from runtime_paths import get_coc_root, validate_component


WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def extract_docx(path: Path) -> str:
    """Extract non-empty paragraphs from a DOCX package."""

    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError(f"无法读取 DOCX {path}: {exc}") from exc

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError(f"DOCX XML 损坏 {path}: {exc}") from exc

    paragraphs: list[str] = []
    for paragraph in root.iter(WORD_NS + "p"):
        line = "".join(node.text or "" for node in paragraph.iter(WORD_NS + "t"))
        if line.strip():
            paragraphs.append(line)
    return "\n".join(paragraphs)


def collect_docx(input_path: Path, recursive: bool = True) -> list[Path]:
    if input_path.is_file():
        return [input_path] if input_path.suffix.lower() == ".docx" else []
    if not input_path.is_dir():
        return []
    iterator = input_path.rglob("*.docx") if recursive else input_path.glob("*.docx")
    return sorted(
        (path for path in iterator if not path.name.startswith("~$")),
        key=lambda path: str(path).casefold(),
    )


def extract_package(input_path: Path, output_path: Path, recursive: bool = True) -> int:
    files = collect_docx(input_path, recursive=recursive)
    if not files:
        safe_print(f"错误: 未找到 DOCX 文件: {input_path}", file=sys.stderr)
        return 1

    parts: list[str] = []
    base = input_path if input_path.is_dir() else input_path.parent
    for path in files:
        relative = path.relative_to(base) if path != input_path else Path(path.name)
        try:
            text = extract_docx(path)
        except ValueError as exc:
            safe_print(f"错误: {exc}", file=sys.stderr)
            return 2
        parts.extend((f"########## 文件：{relative.as_posix()} ##########", text, ""))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(parts), encoding="utf-8")
    safe_print(f"已提取 {len(files)} 个 DOCX")
    safe_print(f"输出: {output_path} ({output_path.stat().st_size} bytes)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CoC Word 模组包提取")
    parser.add_argument("mod_name", nargs="?", help="模组名；默认读取 coc/mod/<模组名>/")
    parser.add_argument("--input", help="单个 DOCX 或包含 DOCX 的目录")
    parser.add_argument("--output", help="输出 TXT；默认 coc/build/modules/<模组名>.txt")
    parser.add_argument("--no-recursive", action="store_true", help="输入目录时不递归扫描")
    parser.add_argument(
        "--root",
        help="coc 运行时根；默认由脚本位置推导，也可使用 COC_ROOT 环境变量",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    root = get_coc_root(args.root)
    if not args.mod_name and not args.input:
        parser.error("请提供模组名或 --input")

    try:
        module_name = validate_component(args.mod_name, "模组名") if args.mod_name else None
    except ValueError as exc:
        parser.error(str(exc))
    input_path = Path(args.input).expanduser().resolve() if args.input else root / "mod" / module_name
    if args.output:
        output_path = Path(args.output).expanduser().resolve()
    else:
        output_name = module_name or input_path.stem
        output_path = root / "build" / "modules" / f"{output_name}.txt"
    return extract_package(input_path, output_path, recursive=not args.no_recursive)


if __name__ == "__main__":
    raise SystemExit(main())
