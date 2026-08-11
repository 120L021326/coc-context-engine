"""Read-only, bounded lookup over the user's private CoC 7e rule build."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


RULE_SOURCE_IDS = (
    "keeper-01-introduction", "keeper-02-mythos", "keeper-03-character-creation",
    "keeper-04-skills", "keeper-05-game-system", "keeper-06-combat",
    "keeper-07-chase", "keeper-08-sanity", "keeper-09-magic",
    "keeper-10-keeper", "keeper-11-tomes", "keeper-12-spells",
    "keeper-13-alien-technology", "keeper-14-monsters",
    "keeper-15-scenarios", "keeper-16-appendices",
    "investigator-01-introduction", "investigator-02-dunwich",
    "investigator-03-character-creation", "investigator-04-occupations",
    "investigator-05-skills", "investigator-06-organizations",
    "investigator-07-careers", "investigator-08-roaring-twenties",
    "investigator-09-player-advice", "investigator-10-reference",
    "quickstart-01-overview", "quickstart-02-character-creation",
    "quickstart-03-game-system", "quickstart-04-sanity",
    "quickstart-05-combat", "quickstart-06-health",
    "quickstart-07-rewards",
)

_PAGE_MARKER = re.compile(r"^@@pdf_p(\d+)@@\s*$", re.MULTILINE)
_TOKEN = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]", re.IGNORECASE)


def _normalized(value: str) -> str:
    return "".join(_TOKEN.findall(value.casefold()))


def _bigrams(value: str) -> set[str]:
    normalized = _normalized(value)
    return {normalized[index : index + 2] for index in range(max(0, len(normalized) - 1))}


def _score(query: str, text: str) -> int:
    query_normalized, text_normalized = _normalized(query), _normalized(text)
    if not query_normalized or not text_normalized:
        return 0
    score = 100 if query_normalized in text_normalized else 0
    query_words = {item.casefold() for item in re.findall(r"[a-z0-9]{2,}", query, re.IGNORECASE)}
    score += sum(20 for word in query_words if word in text.casefold())
    pairs = _bigrams(query)
    if pairs:
        score += round(60 * len(pairs.intersection(_bigrams(text))) / len(pairs))
    return score


def _page_blocks(text: str) -> list[tuple[int, str]]:
    matches = list(_PAGE_MARKER.finditer(text))
    result: list[tuple[int, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        if body:
            result.append((int(match.group(1)), body))
    return result


def lookup_rule(coc_root: str | Path, source_id: str, query: str) -> dict[str, Any]:
    """Return at most three scored excerpts without exposing arbitrary paths."""

    source_id, query = str(source_id).strip(), str(query).strip()
    if source_id not in RULE_SOURCE_IDS:
        raise ValueError(f"unknown rule source_id: {source_id}")
    if not 2 <= len(query) <= 200:
        raise ValueError("query length must be between 2 and 200 characters")

    root = Path(coc_root).resolve() / "build" / "rules" / "coc7e"
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("private rule library is not built; run coc/scripts/build_rule_library.py")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("schema_version") != 1 or manifest.get("library_id") != "coc7e":
        raise ValueError("rule library manifest is invalid")
    record = (manifest.get("sources") or {}).get(source_id)
    if not isinstance(record, dict):
        raise ValueError(f"rule source is absent from manifest: {source_id}")
    relative = Path(str(record.get("path", "")))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("rule source path is unsafe")
    path = (root / relative).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("rule source escapes private rule library") from exc
    if not path.is_file():
        raise FileNotFoundError(f"built rule source does not exist: {source_id}")

    pages = _page_blocks(path.read_text(encoding="utf-8-sig"))
    candidates: list[tuple[int, int, int, str]] = []
    for index, (page, body) in enumerate(pages):
        has_next = index + 1 < len(pages)
        next_body = pages[index + 1][1] if has_next else ""
        window = body + ("\n\n" + next_body if next_body else "")
        score = _score(query, window)
        if score:
            candidates.append((score, page, pages[index + 1][0] if has_next else page, window))
    candidates.sort(key=lambda row: (-row[0], row[1]))

    excerpts: list[dict[str, Any]] = []
    used_pages: set[int] = set()
    remaining = 9000
    for score, page, end_page, body in candidates:
        if page in used_pages or remaining <= 0:
            continue
        text = body[: min(3000, remaining)].rstrip()
        if not text:
            continue
        excerpts.append({
            "pdf_pages": [page, end_page] if end_page != page else [page],
            "score": score,
            "text": text,
        })
        used_pages.update(range(page, end_page + 1))
        remaining -= len(text)
        if len(excerpts) == 3:
            break

    return {
        "status": "rule_excerpt" if excerpts else "no_match",
        "source_id": source_id,
        "query": query,
        "book_title": record.get("book_title", ""),
        "chapter_title": record.get("chapter_title", ""),
        "excerpts": excerpts,
    }
