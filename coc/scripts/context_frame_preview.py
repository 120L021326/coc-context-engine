#!/usr/bin/env python3
"""Preview the exact request-local frames produced by the coc_frame engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from console_io import safe_print
from runtime_paths import get_coc_root


def load_conversation(path: str | None) -> list[dict]:
    if not path:
        return []
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("conversation JSON 必须是消息对象数组")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="预览 coc_frame 每轮上下文包")
    parser.add_argument("--incoming", default="继续", help="模拟当前玩家消息")
    parser.add_argument("--conversation", help="可选：OpenAI 消息数组 JSON 文件")
    parser.add_argument("--budget", type=int, default=0, help="模拟模型上下文长度；0 表示不限制")
    parser.add_argument("--root", help="coc 运行时根")
    parser.add_argument("--summary", action="store_true", help="只显示签名、来源和长度")
    args = parser.parse_args()

    coc_root = get_coc_root(args.root)
    plugin_parent = coc_root.parent / "plugins" / "context_engine"
    if not plugin_parent.is_dir():
        parser.error(f"仓库中找不到插件目录: {plugin_parent}")
    sys.path.insert(0, str(plugin_parent))
    from coc_frame.assembler import FrameAssembler

    conversation = load_conversation(args.conversation)
    incoming = {"role": "user", "content": args.incoming}
    request = [{"role": "system", "content": "<Hermes system prompt>"}, incoming]
    try:
        assembled = FrameAssembler(coc_root).assemble(
            request,
            conversation_messages=conversation,
            incoming_message=incoming,
            budget_tokens=args.budget,
        )
    except Exception as exc:
        safe_print(f"错误: {exc}", file=sys.stderr)
        return 1

    safe_print(
        json.dumps(
            {
                "canonical_signature": assembled.canonical_signature,
                "route_signature": assembled.route_signature,
                "estimated_tokens": assembled.estimated_tokens,
                "sources": list(assembled.sources),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not args.summary:
        for index, message in enumerate(assembled.messages):
            safe_print(f"\n===== MESSAGE {index}: {message['role']} =====")
            safe_print(message.get("content", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
