import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app
from validation import read_json, validate
from workflows import prepare_generation, read_corpora


class QuestionTests(unittest.TestCase):
    def setUp(self):
        self.row = read_json(Path(__file__).parent / "fixtures/analysis.json")
        self.question = {
            "id": "Q1", "number": "問1", "pages": [1], "format": "single_choice",
            "prompt": "What did the writer borrow?", "constraints": ["1つ選択"],
            "choices": [{"id": "A", "text": "A drill"}, {"id": "B", "text": "A shelf"}],
            "answer": {"status": "proposed", "source": "", "choice_ids": ["A"], "text": ""},
            "evidence": [{"paragraph": 1, "quote": "I eventually borrowed one from a friend."}],
            "solution_steps": ["borrowed の目的語 one を確認する。", "前文の a drill を指すため A。"],
            "choice_explanations": [{"choice_id": "A", "explanation": "借りた道具。"},
                                    {"choice_id": "B", "explanation": "作ろうとした物。"}],
            "review_notes": [],
        }
        self.row["questions"] = [self.question]

    def test_roundtrip(self):
        self.assertEqual(validate(self.row), [])
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "example.sqlite")
            with patch.object(app, "get_db_path", return_value=db):
                pid, _ = app.insert_or_update_unified_json(self.row, None, False)
                loaded = app.load_unified_json(pid)
                self.assertEqual(loaded["questions"], [self.question])
                loaded.pop("questions")
                app.insert_or_update_unified_json(loaded, pid, True)
                _, raw = app.build_jsonl_filtered(db, [], [], None, None)
                self.assertEqual(json.loads(raw), self.row)
        rows, reports = read_corpora([("input.jsonl", raw)])
        profile, _ = prepare_generation(rows, reports, {self.row["meta"]["source_exam"]: "共通テスト"},
                                        "single_university", "", {}, "", False, False)
        self.assertEqual(profile["university_profiles"][0]["observed_question_formats"], {"single_choice": 1})

    def test_bad_references(self):
        self.question["answer"].update(status="official", choice_ids=["X"])
        self.question["evidence"][0]["paragraph"] = 3
        self.assertGreaterEqual(len(validate(self.row)), 3)
