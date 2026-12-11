import copy
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from streamlit.testing.v1 import AppTest

from validate_grading import validate, validate_companion
from validation import read_json
from workflows import (
    DIMENSIONS, analysis_package, analysis_request, check_analysis, model_json,
    prepare_generation, read_corpora,
)

ROOT = Path(__file__).resolve().parents[1]


def analysis_fixture():
    return read_json(ROOT / "tests/fixtures/analysis.json")


def grading_fixture():
    return {
        "schema_version": "1.0.0", "material_id": "SAMPLE-001", "revision": 1,
        "target": {
            "university": "架空大学", "exam_session": None, "question_scope": "独立問題",
            "course_group": "OTHER", "basis": "user_specified", "basis_notes": "架空の演習",
        },
        "purpose": "other", "review_status": "draft", "total_points": 1,
        "time_minutes": None, "passages": [], "notes": "",
        "items": [{
            "item_id": "Q01", "display_number": "1", "passage_id": None,
            "prompt": "Write the past tense of walk.", "max_points": 1,
            "type": "short_exact", "grading_mode": "deterministic",
            "skills": {"primary": "GRAM_FORM", "secondary": [], "rg_tags": ["RG2-2b"]},
            "evidence": [], "explanation": "規則動詞なので -ed を付けます。",
            "error_hypotheses": [], "notes": "", "accepted_answers": ["walked"],
            "normalization": ["trim"],
        }],
    }


class WorkflowTests(unittest.TestCase):
    def test_analysis_contract_and_fenced_response(self):
        obj = analysis_fixture()
        meta = obj["meta"]
        request = analysis_request(obj["text"]["passage"], meta["source_exam"], meta["year"],
                                   meta["level_tag"], "RGL")
        with ZipFile(BytesIO(analysis_package(request))) as archive:
            self.assertIn("analysis/analysis_prompt_ex.md", archive.namelist())
            self.assertEqual(json.loads(archive.read("analysis_request.json")), request)
        raw = "```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"
        self.assertEqual(check_analysis(model_json(raw), request), [])
        obj["grammar_analysis"][0]["tag_ver2"] = ["RG1-1a: SV（自動詞文型）"]
        self.assertIn("指定のタグ体系", check_analysis(obj, request)[0])
        obj["grammar_analysis"][1]["tag_ver2"] = ["RG1-1c"]
        self.assertEqual(check_analysis(obj, dict(request, tag_system="RG")), [])
        obj["text"]["passage"] += " It was useful."
        self.assertIn("text.passage: source mismatch", check_analysis(obj, request))

    def test_group_uses_exact_selected_sources_and_reports_duplicate(self):
        a = analysis_fixture()
        a["meta"]["source_exam"] = "架空A大学 第1問"
        b = copy.deepcopy(a)
        b["meta"]["source_exam"] = "架空B大学 第2問"
        b["meta"]["word_count"] = "999"
        omitted = copy.deepcopy(a)
        omitted["meta"]["source_exam"] += " 追加資料"
        data = "\n".join(json.dumps(row) for row in (a, b, a, omitted)).encode()
        records, reports = read_corpora([("sample.jsonl", data)])
        targets = {a["meta"]["source_exam"]: "架空A大学", b["meta"]["source_exam"]: "架空B大学"}
        profile, package = prepare_generation(records, reports, targets, "group_fusion",
                                              "架空A大学=60\n架空B大学=40", {}, "", False, False)
        self.assertEqual(profile["selected_records"], 2)
        self.assertEqual([row["reason"] for row in profile["excluded_records"]],
                         ["duplicate_source_year_passage", "source_not_selected"])
        self.assertFalse(profile["university_profiles"][1]["references"][0]["word_count_matches"])
        with ZipFile(BytesIO(package)) as archive:
            request = json.loads(archive.read("generation_request.json"))
            self.assertEqual(request["fusion_weights"], {"架空A大学": 60, "架空B大学": 40})
            self.assertEqual(request["dimension_profile_ids"]["question_format"], [])
            self.assertEqual([json.loads(line) for line in archive.read("references.jsonl").splitlines()], [a, b])
        with self.assertRaisesRegex(ValueError, "合計"):
            prepare_generation(records, reports, targets, "group_fusion",
                               "架空A大学=40\n架空B大学=40", {}, "", False, False)
        with self.assertRaisesRegex(ValueError, "2種類"):
            prepare_generation(records, reports, targets, "hybrid", "",
                               {key: list(targets.values()) for key in DIMENSIONS}, "", True, False)
        dimensions = {key: [] for key in DIMENSIONS}
        dimensions["vocabulary"] = ["架空A大学"]
        dimensions["syntax"] = ["架空B大学"]
        _, package = prepare_generation(records, reports, targets, "hybrid", "",
                                        dimensions, "", True, False)
        with ZipFile(BytesIO(package)) as archive:
            request = json.loads(archive.read("generation_request.json"))
            self.assertEqual(request["deliverable"], "material_only")
            self.assertEqual(request["dimension_profile_ids"]["syntax"], ["U02"])

    def test_jsonl_checks_all_records(self):
        with self.assertRaisesRegex(ValueError, "sample.jsonl:3"):
            read_corpora([("sample.jsonl", json.dumps(analysis_fixture()).encode() + b"\n\n[]\n")])

    def test_grading_both_versions_and_companion_consistency(self):
        grading = grading_fixture()
        self.assertEqual(validate(grading), [])
        grading["schema_version"] = "1.1.0"
        target = grading["target"]
        university = target["university"]
        target.update({
            "generation_mode": "single_university", "target_universities": [university],
            "university_profiles": [{"profile_id": "U01", "university": university,
                                     "source_files": ["sample.jsonl"], "record_count": 1,
                                     "question_scope": "独立問題"}],
            "fusion_weights": {university: 100}, "weight_policy": "equal",
            "dimension_sources": {
                name: {"profile_ids": ["U01"], "basis": "estimated", "rationale": "例題を参照"}
                for name in DIMENSIONS
            },
            "fusion_rationale": "単独資料を参照",
        })
        self.assertEqual(validate(grading), [])
        self.assertTrue(validate_companion(grading, {"material_id": "OTHER"}, "metadata.json"))
        target["fusion_weights"][university] = 98
        grading["total_points"] = 3
        errors = validate(grading)
        self.assertIn("target: fusion_weights must total 100 percent", errors)
        self.assertIn("total_points mismatch", errors)

    def test_streamlit_analysis_save_and_db_generation(self):
        obj = analysis_fixture()
        with tempfile.TemporaryDirectory() as directory:
            db = str(Path(directory) / "work.sqlite")
            with patch.dict(os.environ, {"UESI_DB_PATH": db, "UESI_DB_DIR": directory}):
                ui = AppTest.from_file(str(ROOT / "app.py")).run(timeout=30)
                ui.text_area(key="ai_passage").set_value(obj["text"]["passage"])
                ui.text_input(key="ai_source").set_value(obj["meta"]["source_exam"])
                ui.selectbox(key="ai_level").select("[KYOTSU]")
                ui.text_area(key="ai_returned_analysis").set_value(json.dumps(obj, ensure_ascii=False))
                ui.run(timeout=30)
                self.assertFalse(ui.exception)
                self.assertTrue(ui.button(key="ai_save").disabled)
                confirm = next(box for box in ui.checkbox if box.key and box.key.startswith("ai_confirm_"))
                confirm.check().run(timeout=30)
                ui.button(key="ai_save").click().run(timeout=30)
                self.assertFalse(ui.exception)
                self.assertTrue(any("未監査の解析を登録しました" in msg.value for msg in ui.success))
                selected = next(widget for widget in ui.multiselect if widget.label == "採用する出典・大問")
                selected.set_value([obj["meta"]["source_exam"]]).run(timeout=30)
                target = next(widget for widget in ui.text_input if widget.label.startswith("対象名 —"))
                target.set_value("共通テスト").run(timeout=30)
                self.assertFalse(ui.exception)
                self.assertTrue(any(widget.label == "生成依頼ZIP" for widget in ui.get("download_button")))
                next(widget for widget in ui.text_area if widget.label == "採点JSON").set_value(
                    json.dumps(grading_fixture(), ensure_ascii=False)
                )
                next(btn for btn in ui.button if btn.label == "採点データを検証").click().run(timeout=30)
                self.assertFalse(ui.exception)
                self.assertTrue(any("採点データの機械検証を通過しました" in msg.value for msg in ui.success))
            with closing(sqlite3.connect(db)) as conn:
                meta = json.loads(conn.execute("SELECT meta_json FROM passages").fetchone()[0])
            self.assertEqual(meta["analysis_review"], "unreviewed")
