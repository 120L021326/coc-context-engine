#!/usr/bin/env python3
"""CoC 模组 PDF → 文本提取脚本。

用法:
  python extract_module.py "模组名"          # 从 mod/<模组名>/<模组名>.pdf 提取
  python extract_module.py "模组名" --all    # 提取后同时列出章节边界供人工确认
  python extract_module.py --list            # 列出 mod/ 下所有模组及提取状态

约定:
  - 模组 PDF 位于 coc/mod/<模组名>/<模组名>.pdf
  - 提取文本输出到 coc/build/modules/<模组名>.txt
  - 展示材料/地图位于 coc/mod/<模组名>/展示材料和地图/
  - 项目根（coc/）由脚本位置自动推导，可整体移动

依赖: pip install pymupdf
"""
import argparse
import os
import re
import sys

COC_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD_DIR = os.path.join(COC_ROOT, "mod")
OUT_DIR = os.path.join(COC_ROOT, "build", "modules")


def find_pdf(mod_name):
    """在 mod/<name>/ 下找 PDF（容忍文件名不完全等于目录名）。"""
    d = os.path.join(MOD_DIR, mod_name)
    if not os.path.isdir(d):
        return None, f"模组目录不存在: {d}"
    pdfs = [f for f in os.listdir(d) if f.lower().endswith(".pdf")]
    if not pdfs:
        return None, f"{d} 下没有 PDF 文件"
    # 优先精确匹配目录名
    exact = [f for f in pdfs if os.path.splitext(f)[0] == mod_name]
    pick = exact[0] if exact else pdfs[0]
    return os.path.join(d, pick), None


def extract(mod_name, verbose=False):
    import fitz  # pymupdf

    pdf_path, err = find_pdf(mod_name)
    if err:
        print(f"错误: {err}")
        return 1

    doc = fitz.open(pdf_path)
    pages = []
    for p in range(len(doc)):
        pages.append(f"\n@@p{p+1}@@\n" + doc[p].get_text())

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{mod_name}.txt")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(pages))

    print(f"已提取: {pdf_path}")
    print(f"页数: {len(doc)}")
    print(f"输出: {out_path} ({os.path.getsize(out_path)} bytes)")

    if verbose or True:
        # 自动找章节边界（Chapter N / 第X章 标题行）
        full = "".join(pages)
        print("\n=== 章节边界候选 ===")
        for m in re.finditer(r"(?:Chapter\s+\d+|第[一二三四五六七八九十百]+[章节])\s*[：: ]*([^\n]{0,40})", full):
            page = full[: m.start()].count("@@p")
            line = m.group(0).strip().replace("\n", " ")[:60]
            print(f"  p{page+1}: {line}")
    return 0


def list_mods():
    if not os.path.isdir(MOD_DIR):
        print("mod/ 目录不存在")
        return
    print("mod/ 下的模组:")
    for name in sorted(os.listdir(MOD_DIR)):
        d = os.path.join(MOD_DIR, name)
        if not os.path.isdir(d):
            continue
        pdfs = [f for f in os.listdir(d) if f.lower().endswith(".pdf")]
        extracted = os.path.exists(os.path.join(OUT_DIR, f"{name}.txt"))
        imgs = []
        img_dir = os.path.join(d, "展示材料和地图")
        if os.path.isdir(img_dir):
            imgs = [f for f in os.listdir(img_dir) if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
        status = "已提取" if extracted else "未提取"
        print(f"  - {name} [PDF: {len(pdfs)} | 图片: {len(imgs)} | {status}]")


def main():
    ap = argparse.ArgumentParser(description="CoC 模组 PDF 提取")
    ap.add_argument("mod_name", nargs="?", help="模组名（对应 mod/<模组名>/ 目录）")
    ap.add_argument("--list", action="store_true", help="列出所有模组")
    args = ap.parse_args()

    if args.list:
        list_mods()
        return 0
    if not args.mod_name:
        ap.print_help()
        return 1
    return extract(args.mod_name)


if __name__ == "__main__":
    sys.exit(main())
