#!/usr/bin/env python3
"""Extract a CoC module PDF into page-marked UTF-8 text."""

from __future__ import annotations

import argparse
import re
import sys
from io import BytesIO
from pathlib import Path

from console_io import safe_print
from runtime_paths import get_coc_root, validate_component


CHAPTER_PATTERN = re.compile(
    r"(?:Chapter\s+\d+|第[一二三四五六七八九十百]+[章节])\s*[：: ]*([^\n]{0,40})",
    re.IGNORECASE,
)


def find_pdf(mod_name: str, coc_root: Path) -> tuple[Path | None, str | None]:
    """Find a PDF under ``mod/<name>/``, preferring an exact stem match."""

    try:
        mod_name = validate_component(mod_name, "模组名")
    except ValueError as exc:
        return None, str(exc)
    module_dir = coc_root / "mod" / mod_name
    if not module_dir.is_dir():
        return None, f"模组目录不存在: {module_dir}"
    pdfs = sorted(
        (path for path in module_dir.iterdir() if path.is_file() and path.suffix.lower() == ".pdf"),
        key=lambda path: path.name.casefold(),
    )
    if not pdfs:
        return None, f"{module_dir} 下没有 PDF 文件"
    exact = [path for path in pdfs if path.stem == mod_name]
    return (exact[0] if exact else pdfs[0]), None


def chapter_candidates(text: str) -> list[tuple[int, str]]:
    candidates: list[tuple[int, str]] = []
    for match in CHAPTER_PATTERN.finditer(text):
        page = text[: match.start()].count("@@p") or 1
        line = match.group(0).strip().replace("\n", " ")[:60]
        candidates.append((page, line))
    return candidates


def extract(mod_name: str, coc_root: Path, show_chapters: bool = False) -> int:
    try:
        import fitz
    except ImportError:
        fitz = None

    pdf_path, error = find_pdf(mod_name, coc_root)
    if error:
        safe_print(f"错误: {error}", file=sys.stderr)
        return 1
    assert pdf_path is not None

    pages: list[str] = []
    if fitz is not None:
        with fitz.open(pdf_path) as document:
            for index, page in enumerate(document, start=1):
                pages.append(f"\n@@p{index}@@\n{page.get_text()}")
            page_count = len(document)
    else:
        try:
            from pypdf import PdfReader
        except ImportError:
            safe_print("错误: 缺少 PyMuPDF；也没有可用的 pypdf 后备。请安装 requirements.txt。", file=sys.stderr)
            return 2
        document = PdfReader(BytesIO(pdf_path.read_bytes()))
        for index, page in enumerate(document.pages, start=1):
            pages.append(f"\n@@p{index}@@\n{page.extract_text() or ''}")
        page_count = len(document.pages)

    output_dir = coc_root / "build" / "modules"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{validate_component(mod_name, '模组名')}.txt"
    full_text = "".join(pages)
    output_path.write_text(full_text, encoding="utf-8")

    safe_print(f"已提取: {pdf_path}")
    safe_print(f"页数: {page_count}")
    safe_print(f"输出: {output_path} ({output_path.stat().st_size} bytes)")
    if show_chapters:
        safe_print("\n=== 章节边界候选 ===")
        candidates = chapter_candidates(full_text)
        if not candidates:
            safe_print("  （未识别到显式章节标题）")
        for page, line in candidates:
            safe_print(f"  p{page}: {line}")
    return 0


def list_modules(coc_root: Path) -> int:
    module_dir = coc_root / "mod"
    output_dir = coc_root / "build" / "modules"
    if not module_dir.is_dir():
        safe_print(f"mod/ 目录不存在: {module_dir}")
        return 0
    safe_print(f"mod/ 下的模组（{module_dir}）：")
    for directory in sorted(
        (path for path in module_dir.iterdir() if path.is_dir()),
        key=lambda path: path.name.casefold(),
    ):
        pdf_count = sum(1 for path in directory.iterdir() if path.suffix.lower() == ".pdf")
        image_dir = directory / "展示材料和地图"
        image_count = (
            sum(
                1
                for path in image_dir.iterdir()
                if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            )
            if image_dir.is_dir()
            else 0
        )
        status = "已提取" if (output_dir / f"{directory.name}.txt").exists() else "未提取"
        safe_print(f"  - {directory.name} [PDF: {pdf_count} | 图片: {image_count} | {status}]")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CoC 模组 PDF 提取")
    parser.add_argument("mod_name", nargs="?", help="模组名（对应 coc/mod/<模组名>/）")
    parser.add_argument("--list", action="store_true", help="列出所有模组")
    parser.add_argument("--all", action="store_true", help="提取后列出章节边界候选")
    parser.add_argument(
        "--root",
        help="coc 运行时根；默认由脚本位置推导，也可使用 COC_ROOT 环境变量",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    root = get_coc_root(args.root)
    if args.list:
        return list_modules(root)
    if not args.mod_name:
        parser.error("请提供模组名，或使用 --list")
    return extract(args.mod_name, root, show_chapters=args.all)


if __name__ == "__main__":
    raise SystemExit(main())
