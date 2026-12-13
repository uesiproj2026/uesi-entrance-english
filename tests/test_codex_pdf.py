import json
import unittest
from unittest.mock import patch
from pathlib import Path
from subprocess import CompletedProcess

import pymupdf

from codex_workflow import run_codex
from exam_pdf import markdown_pdf
from workflows import analysis_package, analysis_request


class IntegrationTests(unittest.TestCase):
    def test_pdf(self):
        raw = markdown_pdf("# 英語演習\n\n" + "Mina opened the window.\n\n" * 80 + "最後の設問")
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            self.assertGreater(len(doc), 1)
            self.assertIn("最後の設問", doc[-1].get_text())

    @patch("codex_workflow.shutil.which", return_value="codex")
    @patch("codex_workflow.subprocess.run")
    def test_request_workspace(self, run, which):
        def execute(args, cwd, **kwargs):
            self.assertIn("read-only", args)
            self.assertTrue((Path(cwd) / "analysis_request.json").exists())
            self.assertFalse(list(Path(cwd).rglob("*.sqlite")))
            Path(args[args.index("-o") + 1]).write_text("{}")
            return CompletedProcess(args, 0)
        run.side_effect = execute
        request = analysis_request("Hello.", "練習", "", "[HS]", "RGL")
        self.assertEqual(json.loads(run_codex(analysis_package(request))), {})
        self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())
