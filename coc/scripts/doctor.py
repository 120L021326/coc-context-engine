#!/usr/bin/env python3
"""Diagnose a CoC AI Keeper checkout or deployed runtime."""

from __future__ import annotations

import argparse
import importlib.util
import json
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
        "import_module_archive.py",
        "build_rule_library.py",
        "extract_docx_pkg.py",
        "session_state.py",
        "context_frame_preview.py",
        "console_io.py",
        "runtime_paths.py",
    ):
        check((scripts / name).is_file(), f"scripts/{name}", f"缺少 scripts/{name}", errors)

    warn(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "建议使用 Python 3.10+")
    if importlib.util.find_spec("fitz") is not None:
        safe_print("[OK] PDF 提取后端：PyMuPDF")
    elif importlib.util.find_spec("pypdf") is not None:
        safe_print("[OK] PDF 提取后端：pypdf（后备）")
    else:
        safe_print("[WARN] 未安装 PyMuPDF 或 pypdf；PDF 提取不可用")
    for directory in ("mod", "rules", "build", "saves"):
        warn((root / directory).is_dir(), f"coc/{directory}/ 已存在", f"coc/{directory}/ 尚未创建（首次使用时可创建）")

    rule_manifest = root / "build" / "rules" / "coc7e" / "manifest.json"
    if rule_manifest.is_file():
        try:
            value = json.loads(rule_manifest.read_text(encoding="utf-8-sig"))
            sources = value.get("sources") or {}
            missing = [source_id for source_id, row in sources.items() if not (rule_manifest.parent / str(row.get("path", ""))).is_file()]
            check(value.get("schema_version") == 1 and value.get("library_id") == "coc7e" and len(sources) == 33 and not missing, "CoC7e 私有规则库（33 个章节源）", f"CoC7e 规则库 manifest 或章节文件无效: missing={missing}", errors)
        except (OSError, ValueError, TypeError) as exc:
            check(False, "", f"无法读取 CoC7e 规则库: {exc}", errors)
    else:
        warn(False, "", "尚未构建 CoC7e 私有规则库；lookup_rule 不可用")

    plugin = root.parent / "plugins" / "context_engine" / "coc_frame"
    if plugin.is_dir():
        for name in ("__init__.py", "engine.py", "assembler.py", "state_contract.py", "state_store.py", "character_store.py", "character_creation.py", "standard_skills.py", "coc_adapter.py", "trpg_kernel/intent_ir.py", "errors.py", "plugin.yaml"):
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
        guard_ready = 'version: "3.0.0"' in manifest_text and "pre_tool_call" in manifest_text and "transform_llm_output" in manifest_text
    check(guard_ready, "coc_delivery_guard 3.0.0 编译回合与原子交付保护", "缺少 coc_delivery_guard 3.0.0 或 pre_tool_call/transform_llm_output hook", errors)

    plugin_manifest = plugin / "plugin.yaml"
    if plugin_manifest.is_file():
        check('version: "6.2.0"' in plugin_manifest.read_text(encoding="utf-8-sig"), "coc_frame 6.2.0", "coc_frame 插件版本不是 6.2.0", errors)

    state_path = root / "saves" / "context_state.json"
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            check(state.get("schema_version") == 6, "context_state schema v6", "context_state 只接受 schema_version=6", errors)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            check(False, "", "context_state.json 无法解析", errors)
    saves_root = root / "saves"
    allowed_active_json = {"context_state.json", "event_index.json"}
    unsupported_active_json = [
        path for path in saves_root.glob("*.json")
        if path.name not in allowed_active_json and "backup" not in path.name.casefold()
    ] if saves_root.is_dir() else []
    check(not unsupported_active_json, "运行状态目录只含当前格式文件", f"发现不受支持的活动 JSON 文件: {[path.name for path in unsupported_active_json]}", errors)

    character_root = root / "saves" / "characters"
    if character_root.is_dir():
        canonical = list(character_root.glob("*/character.json"))
        allowed_profile_files = {"character.json", "core.md"}
        unsupported_profiles = [path for path in character_root.glob("*.*") if path.is_file()]
        for directory in (path for path in character_root.iterdir() if path.is_dir()):
            unsupported_profiles.extend(path for path in directory.iterdir() if path.is_file() and path.name not in allowed_profile_files)
        check(not unsupported_profiles, f"永久角色档案：{len(canonical)} 个 canonical character.json", f"发现不受支持的角色档案文件: {[path.name for path in unsupported_profiles]}", errors)
        invalid_profiles = []
        for path in canonical:
            try:
                plugin_parent = root.parent / "plugins" / "context_engine"
                if str(plugin_parent) not in sys.path:
                    sys.path.insert(0, str(plugin_parent))
                from coc_frame.character_store import CharacterStore

                CharacterStore(root / "saves").load(path.parent.name)
            except (OSError, ValueError, TypeError, ImportError, json.JSONDecodeError):
                invalid_profiles.append(str(path))
        check(not invalid_profiles, "canonical 角色档案格式有效", f"无效 character.json: {invalid_profiles}", errors)

    guide_root = root / "build" / "guides"
    invalid_manifests = []
    for path in guide_root.glob("*/manifest.json") if guide_root.is_dir() else []:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            plugin_parent = root.parent / "plugins" / "context_engine"
            if str(plugin_parent) not in sys.path:
                sys.path.insert(0, str(plugin_parent))
            from coc_frame.state_store import StateStore

            StateStore(root).load_manifest(path.parent.name)
            if "character_creation_policy" not in manifest:
                invalid_manifests.append(str(path))
        except (OSError, ValueError, TypeError, ImportError, json.JSONDecodeError):
            invalid_manifests.append(str(path))
    check(not invalid_manifests, "guide manifest 均为当前格式", f"无效 guide manifest: {invalid_manifests}", errors)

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
