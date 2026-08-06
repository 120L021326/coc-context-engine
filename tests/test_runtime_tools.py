from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "coc" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import extract_docx_pkg  # noqa: E402
import extract_module  # noqa: E402
import doctor  # noqa: E402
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


class DoctorTests(unittest.TestCase):
    def test_output_survives_legacy_windows_encoding(self):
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
    def test_console_output_survives_legacy_windows_encoding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            buffer = io.BytesIO()
            console = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
            try:
                with mock.patch.object(session_state.sys, "stdout", console):
                    session_state.init_live("示例", root)
                    session_state.archive("示例", root)
                console.flush()
                output = buffer.getvalue().decode("cp1252")
            finally:
                console.detach()

            self.assertIn("[OK]", output)
            self.assertIn(r"\u5df2\u521d\u59cb\u5316", output)

    def test_repeated_archives_never_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            moment = datetime(2026, 8, 5, 12, 34, 56)
            session_state.init_live("示例", root, at=moment)
            first = session_state.archive("示例", root, at=moment)
            second = session_state.archive("示例", root, at=moment)
            third = session_state.archive("示例", root, at=moment)
            self.assertEqual(len({first, second, third}), 3)
            self.assertTrue(all(path.exists() for path in (first, second, third)))
            self.assertTrue(all(path.with_suffix(".context.json").exists() for path in (first, second, third)))
            self.assertTrue((root / "saves" / "live.md").exists())
            self.assertTrue((root / "saves" / "context_state.json").exists())

    def test_archive_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                session_state.archive("../outside", Path(temporary))


if __name__ == "__main__":
    unittest.main()
