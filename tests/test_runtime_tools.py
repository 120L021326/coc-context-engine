from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import warnings
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "coc" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import extract_docx_pkg  # noqa: E402
import extract_module  # noqa: E402
import build_rule_library  # noqa: E402
import doctor  # noqa: E402
import import_module_archive  # noqa: E402
import runtime_paths  # noqa: E402
import session_state  # noqa: E402


class RuntimePathTests(unittest.TestCase):
    def test_explicit_root_precedes_environment(self):
        with tempfile.TemporaryDirectory() as explicit, tempfile.TemporaryDirectory() as env_root:
            with mock.patch.dict(os.environ, {"COC_ROOT": env_root}):
                self.assertEqual(runtime_paths.get_coc_root(explicit), Path(explicit).resolve())

    def test_environment_root(self):
        with tempfile.TemporaryDirectory() as env_root:
            with mock.patch.dict(os.environ, {"COC_ROOT": env_root}):
                self.assertEqual(runtime_paths.get_coc_root(), Path(env_root).resolve())

    def test_module_name_cannot_escape_root(self):
        for value in ("../outside", "a/b", "a\\b", ".."):
            with self.subTest(value=value), self.assertRaises(ValueError):
                runtime_paths.validate_component(value, "模组名")


class ExtractorTests(unittest.TestCase):
    def test_find_pdf_prefers_exact_module_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            module_dir = root / "mod" / "示例"
            module_dir.mkdir(parents=True)
            (module_dir / "其他.pdf").touch()
            exact = module_dir / "示例.pdf"
            exact.touch()
            path, error = extract_module.find_pdf("示例", root)
            self.assertIsNone(error)
            self.assertEqual(path, exact)

    def test_docx_paragraph_extraction(self):
        document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>第一段</w:t></w:r></w:p>
    <w:p><w:r><w:t>第</w:t></w:r><w:r><w:t>二段</w:t></w:r></w:p>
  </w:body>
</w:document>"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sample.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", document)
            self.assertEqual(extract_docx_pkg.extract_docx(path), "第一段\n第二段")

    def test_module_archive_rejects_zip_slip_and_non_pdf(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            unsafe = root / "unsafe.zip"
            with zipfile.ZipFile(unsafe, "w") as archive:
                archive.writestr("../escape.pdf", b"pdf")
            with self.assertRaises(ValueError):
                import_module_archive.import_archive(unsafe, "示例", root)
            no_pdf = root / "no-pdf.zip"
            with zipfile.ZipFile(no_pdf, "w") as archive:
                archive.writestr("展示材料和地图/a.png", b"png")
            with self.assertRaises(ValueError):
                import_module_archive.import_archive(no_pdf, "示例", root)

    def test_module_archive_rejects_absolute_and_duplicate_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index, member in enumerate(("/absolute.pdf", "C:/drive-absolute.pdf")):
                archive_path = root / f"absolute-{index}.zip"
                with zipfile.ZipFile(archive_path, "w") as archive:
                    archive.writestr(member, b"pdf")
                with self.subTest(member=member), self.assertRaises(ValueError):
                    import_module_archive.import_archive(archive_path, "示例", root)

            duplicate = root / "duplicate.zip"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(duplicate, "w") as archive:
                    archive.writestr("source.pdf", b"first")
                    archive.writestr("source.pdf", b"second")
            with self.assertRaises(ValueError):
                import_module_archive.import_archive(duplicate, "示例", root)

    def test_module_archive_is_idempotent_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); archive_path = root / "module.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("source.pdf", b"pdf")
                archive.writestr("展示材料和地图/a.png", b"png")
            result = import_module_archive.import_archive(archive_path, "示例", root)
            self.assertTrue(result["ok"]); self.assertTrue(archive_path.is_file())
            checked = import_module_archive.import_archive(archive_path, "示例", root, check=True)
            self.assertTrue(checked["ok"])

    def test_rule_chapter_contract_is_complete_and_non_overlapping_by_id(self):
        ids = [chapter.source_id for book in build_rule_library.BOOKS.values() for chapter in book["chapters"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), set(build_rule_library.RULE_SOURCE_IDS))
        for book in build_rule_library.BOOKS.values():
            for chapter in book["chapters"]:
                self.assertLessEqual(chapter.start, chapter.end)


class DoctorTests(unittest.TestCase):
    def test_output_survives_restricted_windows_encoding(self):
        buffer = io.BytesIO()
        console = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
        try:
            with mock.patch.object(doctor.sys, "stdout", console):
                errors: list[str] = []
                doctor.check(True, "运行时根存在", "", errors)
                doctor.warn(False, "", "未安装可选依赖")
            console.flush()
            output = buffer.getvalue().decode("cp1252")
        finally:
            console.detach()

        self.assertEqual(errors, [])
        self.assertIn(r"\u8fd0\u884c\u65f6\u6839\u5b58\u5728", output)


class SessionStateTests(unittest.TestCase):
    def test_status_is_read_only_and_understands_v6(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(session_state.status(root)["lifecycle"], "idle")
            path = root / "saves" / "context_state.json"
            path.parent.mkdir(parents=True)
            path.write_text('{"schema_version": 6, "state_version": 1, "lifecycle_state": "active", "setup": null, "event_cursor": 0, "world": {"module_id": "示例", "characters": ["甲"], "intent_programs": {}, "pending_action_gates": {}, "global_clock": {"tick": 0}}}', encoding="utf-8")
            value = session_state.status(root)
            self.assertEqual(value["lifecycle"], "active")
            self.assertEqual(value["characters"], ["甲"])

    def test_noncurrent_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "saves" / "context_state.json"
            path.parent.mkdir(parents=True)
            path.write_text('{"schema_version": 999}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "schema_version must be 6"):
                session_state.status(root)


if __name__ == "__main__":
    unittest.main()
