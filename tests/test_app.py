import os,copy,importlib.util,json,sqlite3,sys,tempfile,unittest
from contextlib import closing
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import app
from streamlit.testing.v1 import AppTest

def fixture():
 return json.loads((ROOT/'tests/fixtures/analysis.json').read_text(encoding='utf-8'))
class DatabaseTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=str(Path(self.tmp.name)/'test.sqlite');self.old=app.get_db_path;app.get_db_path=lambda:self.path
 def tearDown(self):app.get_db_path=self.old;self.tmp.cleanup()
 def test_roundtrip(self):
  obj=fixture();pid,updated=app.insert_or_update_unified_json(obj,None,True);self.assertFalse(updated)
  count,payload=app.build_jsonl_filtered(self.path,[],[],None,None);self.assertEqual(count,1);self.assertEqual(json.loads(payload),obj)
  pid2,updated=app.insert_or_update_unified_json(obj,None,True);self.assertEqual(pid,pid2);self.assertTrue(updated)
  with self.assertRaises(ValueError):app.insert_or_update_unified_json(obj,None,False)
  app.delete_passage(pid)
  with closing(sqlite3.connect(self.path)) as c:
   self.assertEqual(c.execute('select count(*) from grammar_items').fetchone()[0],0)
 def test_rollback_and_close_on_child_failure(self):
  obj=fixture();pid,_=app.insert_or_update_unified_json(obj,None,True)
  with closing(sqlite3.connect(self.path)) as c,c:c.execute("CREATE TRIGGER fail_child BEFORE INSERT ON grammar_items BEGIN SELECT RAISE(ABORT,'forced failure'); END;")
  obj['text']['passage']='Changed.'
  with self.assertRaises(sqlite3.IntegrityError):app.insert_or_update_unified_json(obj,pid,True)
  self.assertEqual(app.load_unified_json(pid)['text']['passage'],fixture()['text']['passage'])
  with closing(sqlite3.connect(self.path,timeout=.1)) as c,c:c.execute('DROP TRIGGER fail_child')
  app.insert_or_update_unified_json(fixture(),pid,True)
 def test_invalid_input_before_mutation(self):
  for obj in [[],{},dict(fixture(),unexpected=True)]:
   with self.assertRaises(ValueError):app.insert_or_update_unified_json(obj,None,True)
  obj=fixture();obj['vocab_analysis']['keywords']*=2
  with self.assertRaises(ValueError):app.insert_or_update_unified_json(obj,None,True)
  for raw in ['{"a":1,"a":2}','{"a":NaN}']:
   with self.assertRaises(ValueError):app.strict_json_loads(raw)
 def test_filters_and_tags(self):
  app.insert_or_update_unified_json(fixture(),None,True)
  self.assertEqual(app.build_jsonl_filtered(self.path,['存在しない'],[],None,None)[0],0)
  self.assertIn('RGL5-1',app.load_all_tag_codes(self.path))
 def test_ui_literal_search(self):
  app.insert_or_update_unified_json(fixture(),None,True)
  at=AppTest.from_file(str(ROOT/'app.py'));at.session_state['db_path']=self.path;at.run(timeout=30)
  self.assertEqual(len(at.exception),0)
  next(x for x in at.text_input if x.label=='キーワード/テーマ/タグ').set_value('[');at.run(timeout=30)
  self.assertEqual(len(at.exception),0)
 def test_ui_save_refresh_export(self):
  at=AppTest.from_file(str(ROOT/'app.py'));at.session_state['db_path']=self.path;at.run(timeout=30)
  next(x for x in at.text_area if x.label=='入力JSON').set_value(json.dumps(fixture(),ensure_ascii=False))
  next(x for x in at.button if x.label=='保存').click();at.run(timeout=30)
  self.assertEqual(len(at.exception),0);self.assertTrue(any(x.label=='英文' and x.value==fixture()['text']['passage'] for x in at.text_area))
  next(x for x in at.button if x.label=='JSONLを生成').click();at.run(timeout=30)
  self.assertEqual(len(at.exception),0);self.assertEqual(json.loads(at.session_state['export_download_data']),fixture())
 def test_ui_create_db_stays_selected(self):
  from unittest.mock import patch
  with patch.dict(os.environ, {"UESI_DB_DIR": self.tmp.name}):
   at=AppTest.from_file(str(ROOT/'app.py'));at.session_state['db_path']=self.path;at.run(timeout=30)
   at.text_input(key='new_db_name').set_value('created.sqlite')
   at.button(key='create_db').click();at.run(timeout=30)
   self.assertEqual(len(at.exception),0)
   self.assertEqual(at.session_state['db_path'],str(Path(self.tmp.name)/'created.sqlite'))
   at.run(timeout=30)
   self.assertEqual(at.session_state['db_path'],str(Path(self.tmp.name)/'created.sqlite'))
 def test_numeric_year_and_duplicate_update(self):
  self.assertEqual(app.coerce_int(2026.0),2026)
  obj=fixture();pid,_=app.insert_or_update_unified_json(obj,None,True)
  obj2=copy.deepcopy(obj);obj2['meta']['topic']='second';pid2,_=app.insert_or_update_unified_json(obj2,None,True)
  with self.assertRaises(ValueError):app.insert_or_update_unified_json(obj,pid2,True)
 def test_editor_remove_first_keyword_preserves_next(self):
  pid,_=app.insert_or_update_unified_json(fixture(),None,True)
  at=AppTest.from_file(str(ROOT/'app.py'));at.session_state['db_path']=self.path;at.run(timeout=30)
  before=list(at.session_state['edit_keywords'])
  at.button(key=f'del_kw_{pid}_0').click();at.run(timeout=30)
  self.assertEqual(len(at.exception),0)
  self.assertEqual(at.text_input(key=f'edit_kw_word_{pid}_0').value,before[1]['word'])
  at.button(key=f'save_edit_{pid}').click();at.run(timeout=30)
  self.assertEqual(len(at.exception),0);self.assertFalse(at.error)
  self.assertEqual(len(app.load_unified_json(pid)['vocab_analysis']['keywords']),len(before)-1)
 def test_editor_save_empty_intent(self):
  obj=fixture();obj['exam_intent']={'why_this_text':'','likely_question_types':[]}
  pid,_=app.insert_or_update_unified_json(obj,None,True)
  at=AppTest.from_file(str(ROOT/'app.py'));at.session_state['db_path']=self.path;at.run(timeout=30)
  at.button(key=f'save_edit_{pid}').click();at.run(timeout=30)
  self.assertEqual(len(at.exception),0);self.assertFalse(at.error)
 def test_cwd_independent_db(self):self.assertTrue(Path(app.DB_PATH).is_absolute())
if __name__=='__main__':unittest.main()
