from io import BytesIO
from pathlib import Path
from unittest.mock import patch
import unittest

from PIL import Image
from streamlit.testing.v1 import AppTest

from validation import read_json


class ImageTests(unittest.TestCase):
    def test_upload_and_review(self):
        fixture = read_json(Path(__file__).parent / "fixtures/analysis.json")
        fixture["questions"] = []
        app = AppTest.from_string("""
import streamlit as st
from image_analysis import image_screen
def save(data):
    st.session_state.saved = data
image_screen("test", save)
""")
        buffer = BytesIO()
        Image.new("RGB", (80, 80), "white").save(buffer, format="JPEG")
        with patch("image_analysis.analyze_images", return_value={"analyses": [fixture], "warnings": []}) as ai:
            app.run(timeout=10)
            app.file_uploader[0].upload("page.jpg", buffer.getvalue(), "image/jpeg").run()
            self.assertFalse(app.exception)
            self.assertTrue(ai.call_args.args[0][0].startswith(b"\x89PNG"))
            self.assertTrue(app.button[-1].disabled)
            app.checkbox[0].check().run()
            app.button[-1].click().run()
            self.assertEqual(app.session_state["saved"], fixture)
            ai.assert_called_once()
            app.button[0].click().run()
            self.assertEqual(ai.call_count, 2)
            self.assertTrue(app.button[-1].disabled)
            app.file_uploader[0].clear().run()
            self.assertFalse(app.text_area)
            app.file_uploader[0].upload("broken.png", b"bad", "image/png").run()
            self.assertTrue(app.error)
            self.assertEqual(ai.call_count, 2)

    def test_tag_contract(self):
        from validation import BASE, grammar_tags, validate
        from validate_grading import validate as validate_grading
        from test_workflows import grading_fixture

        tags = grammar_tags()
        self.assertEqual(len(tags), 28)
        self.assertTrue(all(code.startswith("RGL") for code in tags))
        schema = read_json(BASE / "schema/schema.json")["json_schema"]["schema"]
        items = schema["properties"]["grammar_analysis"]["items"]["properties"]["tag_ver2"]["items"]
        self.assertEqual(set(items["enum"]), tags)
        grading = read_json(BASE / "schema/grading.schema.json")
        self.assertEqual(set(grading["$defs"]["tags"]["properties"]["rg_tags"]["items"]["enum"]), tags)
        row = read_json(BASE / "tests/fixtures/analysis.json")
        row["grammar_analysis"][0]["tag_ver2"] = ["unknown"]
        self.assertTrue(validate(row))
        exercise = grading_fixture()
        exercise["items"][0]["skills"]["rg_tags"] = ["unknown"]
        self.assertTrue(validate_grading(exercise))
