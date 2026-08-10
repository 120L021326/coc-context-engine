#!/usr/bin/env python3
"""Diagnose a CoC AI Keeper checkout or deployed runtime."""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from console_io import safe_print
from runtime_paths import get_coc_root


def check(condition: bool, ok: str, error: str, errors: list[str]) -> None:
    if condition:
        safe_print(f"[OK] {ok}")
    else:
        safe_print(f"[ERROR] {error}")
        errors.append(error)


def warn(condition: bool, ok: str, warning: str) -> None:
    safe_print(f"[OK] {ok}" if condition else f"[WARN] {warning}")


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 CoC AI Keeper 运行环境")
    parser.add_argument(
        "--root",
        help="coc 运行时根；默认由脚本位置推导，也可使用 COC_ROOT 环境变量",
    )
    args = parser.parse_args()
    root = get_coc_root(args.root)
    scripts = root / "scripts"
    errors: list[str] = []

    safe_print(f"CoC root: {root}")
    check(root.is_dir(), "运行时根存在", f"运行时根不存在: {root}", errors)
    for name in (
        "dice.py",
        "extract_module.py",
        "extract_docx_pkg.py",
        "session_state.py",
        "context_frame_preview.py",
        "console_io.py",
        "runtime_paths.py",
    ):
        check((scripts / name).is_file(), f"scripts/{name}", f"缺少 scripts/{name}", errors)

    warn(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "建议使用 Python 3.10+")
    warn(importlib.util.find_spec("fitz") is not None, "PyMuPDF 已安装", "未安装 PyMuPDF；PDF 提取不可用")
    for directory in ("mod", "build", "saves"):
        warn((root / directory).is_dir(), f"coc/{directory}/ 已存在", f"coc/{directory}/ 尚未创建（首次使用时可创建）")

    plugin = root.parent / "plugins" / "context_engine" / "coc_frame"
    if plugin.is_dir():
        for name in ("__init__.py", "engine.py", "assembler.py", "state_contract.py", "plugin.yaml"):
            check(
                (plugin / name).is_file(),
                f"coc_frame/{name}",
                f"coc_frame 插件缺少 {name}",
                errors,
            )
    else:
        warn(False, "", "仓库旁未发现 coc_frame 插件；不影响骰子和模组导入功能")
    guard = root.parent / "plugins" / "coc_delivery_guard"
    guard_manifest = guard / "plugin.yaml"
    guard_ready = guard_manifest.is_file() and (guard / "__init__.py").is_file()
    if guard_ready:
        manifest_text = guard_manifest.read_text(encoding="utf-8-sig")
        guard_ready = 'version: "2.0.0"' in manifest_text and "pre_tool_call" in manifest_text and "transform_llm_output" in manifest_text
    check(guard_ready, "coc_delivery_guard 2.0.0 原子交付保护", "缺少 coc_delivery_guard 2.0.0 或 pre_tool_call/transform_llm_output hook", errors)

    dice_script = scripts / "dice.py"
    if dice_script.is_file():
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, str(dice_script), "--roll", "1d100", "--target", "55"],
            capture_output=True,
            env=environment,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        check(completed.returncode == 0, "骰子脚本冒烟测试", "骰子脚本执行失败", errors)

    if errors:
        safe_print(f"\n诊断失败：{len(errors)} 个错误。")
        return 1
    safe_print("\n诊断通过；WARN 项不会阻止其他功能使用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
