from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from streamlit.testing.v1 import AppTest

import app
from codex_workflow import read_events
from validation import read_json
from workflows import search_terms

ROOT = Path(__file__).resolve().parents[1]


class SearchTests(unittest.TestCase):
    def test_generation_uses_only_matching_passages(self):
        with tempfile.TemporaryDirectory() as directory:
            db = str(Path(directory) / "test.sqlite")
            with patch.dict(os.environ, {"UESI_DB_PATH": db, "UESI_DB_DIR": directory}):
                with patch.object(app, "get_db_path", return_value=db):
                    for topic, level in [("図書館利用", "[KYOTSU]"), ("公園", "[KYOTSU]"), ("図書館", "[PRIV]")]:
                        row = read_json(ROOT / "tests/fixtures/analysis.json")
                        row["meta"].update(topic=topic, level_tag=level, source_exam="架空大学 第1問")
                        app.insert_or_update_unified_json(row, None, False)
                ui = AppTest.from_file(str(ROOT / "app.py")).run(timeout=20)
                ui.text_input(key="gen_query").set_value("架空　AND 図書館 RGL5-1").run()
                self.assertFalse(ui.exception)
                levels = next(w for w in ui.multiselect if w.label == "作問用レベルタグ")
                levels.set_value(["[PRIV]"]).run()
                with patch("workflow_ui.run_codex", return_value='{"material":"Example"}') as run:
                    ui.checkbox(key="gen_material_only").check().run()
                    next(w for w in ui.button if w.label == "Codexで作問").click().run(timeout=10)
                    self.assertFalse(ui.exception)
                    with ZipFile(BytesIO(run.call_args.args[0])) as archive:
                        selected = json.loads(archive.read("references.jsonl"))
                        self.assertEqual(selected["meta"]["level_tag"], "[PRIV]")
                        self.assertEqual(selected["meta"]["topic"], "図書館")
                ui.text_input(key="gen_query").set_value("missing_xyz").run()
                self.assertFalse(any(w.label == "Codexで作問" for w in ui.button))

    def test_normalize_and(self):
        self.assertEqual(search_terms("ＡＢＣ　AND  [HS]"), ["abc", "[hs]"])

    def test_event_stream(self):
        labels = []
        read_events(BytesIO(b'{"type":"turn.started"}\n{"type":"item.completed","item":{"type":"command_execution","aggregated_output":"hidden"}}\n'), labels.append)
        self.assertEqual(labels, ["依頼の処理を開始", "コマンド実行が完了"])
