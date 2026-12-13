import json
import os
from contextlib import closing
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd
import streamlit as st

from validation import analysis_errors, grammar_tags
from workflow_ui import render_workflows

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = os.environ.get("UESI_DB_PATH", str(BASE_DIR / "english_kb.sqlite"))
DB_DIR = os.environ.get("UESI_DB_DIR", str(BASE_DIR / "user_dbs"))
ALL_OPTION = "（全て）"
NONE_OPTION = "（指定なし）"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS passages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_exam     TEXT,
    year            INTEGER,
    level_tag       TEXT,
    topic           TEXT,
    text_type       TEXT,
    word_count      INTEGER,
    meta_json       TEXT,

    passage_en      TEXT NOT NULL,
    passage_jp      TEXT,

    UNIQUE(source_exam, year, topic, text_type)
);

CREATE TABLE IF NOT EXISTS paragraph_roles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id  INTEGER NOT NULL,
    p_index     INTEGER NOT NULL,
    role        TEXT,
    summary_en  TEXT,
    summary_jp  TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE(passage_id, p_index)
);

CREATE TABLE IF NOT EXISTS logic_relations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id  INTEGER NOT NULL,
    type        TEXT NOT NULL,
    from_p      INTEGER,
    to_p        INTEGER,
    note        TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS grammar_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id      INTEGER NOT NULL,
    span_en         TEXT NOT NULL,
    tag_json        TEXT,
    explanation_jp  TEXT,
    difficulty      TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS vocab_keywords (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id  INTEGER NOT NULL,
    word        TEXT NOT NULL,
    level       TEXT,
    note_jp     TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE(passage_id, word)
);

CREATE TABLE IF NOT EXISTS vocab_collocations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id  INTEGER NOT NULL,
    expr        TEXT NOT NULL,
    note_jp     TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE(passage_id, expr)
);

CREATE TABLE IF NOT EXISTS exam_intents (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id          INTEGER NOT NULL,
    why_this_text       TEXT,
    likely_types_json   TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE(passage_id)
);

CREATE TABLE IF NOT EXISTS reuse_notes (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id          INTEGER NOT NULL,
    avoid_grammar_json  TEXT,
    avoid_topic_json    TEXT,
    FOREIGN KEY (passage_id) REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE(passage_id)
);

CREATE INDEX IF NOT EXISTS idx_passages_level ON passages(level_tag);
CREATE INDEX IF NOT EXISTS idx_grammar_passage ON grammar_items(passage_id);
CREATE INDEX IF NOT EXISTS idx_vocab_passage ON vocab_keywords(passage_id);
"""


def get_db_path() -> str:
    return st.session_state.get("db_path", DB_PATH)


def get_conn_for(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def get_conn() -> sqlite3.Connection:
    return get_conn_for(get_db_path())


def clear_editor_state() -> None:
    for key in list(st.session_state.keys()):
        if key.startswith("edit_"):
            st.session_state.pop(key, None)


def clear_indexed_widgets(prefix: str) -> None:
    # Retain the edited list but discard widget values whose indices moved.
    for key in list(st.session_state.keys()):
        if key.startswith(prefix):
            st.session_state.pop(key, None)


def refresh_db_views() -> None:
    st.cache_data.clear()
    clear_editor_state()
    for key in ("vocab_kw", "vocab_coll", "export_download_data", "export_download_count"):
        st.session_state.pop(key, None)


def coerce_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def create_empty_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    conn.close()


def parse_tag_json(tag_json: Optional[str]) -> List[str]:
    if not tag_json:
        return []
    try:
        data = json.loads(tag_json)
    except Exception:
        return [tag_json]
    if isinstance(data, list):
        return [str(item) for item in data]
    if isinstance(data, str):
        return [data]
    return [str(data)]


def extract_tag_codes(raw_tags: Iterable[str]) -> List[str]:
    return [tag for tag in raw_tags if isinstance(tag, str) and tag in grammar_tags()]


def normalize_tag_codes(tag_json: Optional[str]) -> List[str]:
    raw_tags = parse_tag_json(tag_json)
    codes = extract_tag_codes(raw_tags)
    return sorted(set(codes))


def parse_list_field(value: str) -> List[str]:
    if not value:
        return []
    raw = value.replace(",", "\n").splitlines()
    return [item.strip() for item in raw if item.strip()]


def list_to_multiline(items: Iterable[str]) -> str:
    return "\n".join(str(item) for item in items if str(item).strip())


@st.cache_data(show_spinner=False)
def load_keyword_items(
    db_path: str,
    school_query: str,
    level_tag: str,
    year_value: Any,
    word_query: str,
) -> pd.DataFrame:
    year_val = coerce_int(year_value) if year_value not in (ALL_OPTION, "", None) else None
    conn = get_conn_for(db_path)
    sql = """
        SELECT v.passage_id, v.word, v.level, v.note_jp,
               p.source_exam, p.year, p.level_tag, p.topic, p.text_type
        FROM vocab_keywords v
        JOIN passages p ON p.id = v.passage_id
        WHERE 1=1
    """
    params: List[Any] = []
    if school_query:
        sql += " AND p.source_exam LIKE ?"
        params.append(f"%{school_query}%")
    if level_tag and level_tag != ALL_OPTION:
        sql += " AND p.level_tag = ?"
        params.append(level_tag)
    if year_val is not None:
        sql += " AND p.year = ?"
        params.append(year_val)
    if word_query:
        sql += " AND (v.word LIKE ? OR v.note_jp LIKE ?)"
        params.extend([f"%{word_query}%", f"%{word_query}%"])
    sql += " ORDER BY p.year DESC, p.source_exam ASC, v.word ASC"
    df = pd.read_sql_query(sql, conn, params=params)
    conn.close()
    return df


@st.cache_data(show_spinner=False)
def load_collocation_items(
    db_path: str,
    school_query: str,
    level_tag: str,
    year_value: Any,
    expr_query: str,
) -> pd.DataFrame:
    year_val = coerce_int(year_value) if year_value not in (ALL_OPTION, "", None) else None
    conn = get_conn_for(db_path)
    sql = """
        SELECT v.passage_id, v.expr, v.note_jp,
               p.source_exam, p.year, p.level_tag, p.topic, p.text_type
        FROM vocab_collocations v
        JOIN passages p ON p.id = v.passage_id
        WHERE 1=1
    """
    params: List[Any] = []
    if school_query:
        sql += " AND p.source_exam LIKE ?"
        params.append(f"%{school_query}%")
    if level_tag and level_tag != ALL_OPTION:
        sql += " AND p.level_tag = ?"
        params.append(level_tag)
    if year_val is not None:
        sql += " AND p.year = ?"
        params.append(year_val)
    if expr_query:
        sql += " AND (v.expr LIKE ? OR v.note_jp LIKE ?)"
        params.extend([f"%{expr_query}%", f"%{expr_query}%"])
    sql += " ORDER BY p.year DESC, p.source_exam ASC, v.expr ASC"
    df = pd.read_sql_query(sql, conn, params=params)
    conn.close()
    return df


def safe_load_json(value: Any, default):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def chunked(values: List[int], size: int) -> Iterable[List[int]]:
    for i in range(0, len(values), size):
        yield values[i : i + size]


def fetch_grouped(
    conn: sqlite3.Connection,
    table: str,
    passage_ids: List[int],
    order_by: Optional[str] = None,
) -> Dict[int, List[sqlite3.Row]]:
    if not passage_ids:
        return {}
    grouped: Dict[int, List[sqlite3.Row]] = {}
    cursor = conn.cursor()
    order_sql = f" ORDER BY {order_by}" if order_by else ""
    for batch in chunked(passage_ids, 500):
        placeholders = ",".join("?" for _ in batch)
        sql = f"SELECT * FROM {table} WHERE passage_id IN ({placeholders}){order_sql}"
        cursor.execute(sql, batch)
        for row in cursor.fetchall():
            pid = row["passage_id"]
            grouped.setdefault(pid, []).append(row)
    return grouped


def fetch_single_map(
    conn: sqlite3.Connection,
    table: str,
    passage_ids: List[int],
) -> Dict[int, sqlite3.Row]:
    if not passage_ids:
        return {}
    result: Dict[int, sqlite3.Row] = {}
    cursor = conn.cursor()
    for batch in chunked(passage_ids, 500):
        placeholders = ",".join("?" for _ in batch)
        sql = f"SELECT * FROM {table} WHERE passage_id IN ({placeholders})"
        cursor.execute(sql, batch)
        for row in cursor.fetchall():
            result[row["passage_id"]] = row
    return result


def build_unified_json(
    passage: sqlite3.Row,
    paragraph_roles: Dict[int, List[sqlite3.Row]],
    logic_relations: Dict[int, List[sqlite3.Row]],
    grammar_items: Dict[int, List[sqlite3.Row]],
    vocab_keywords: Dict[int, List[sqlite3.Row]],
    vocab_collocations: Dict[int, List[sqlite3.Row]],
    exam_intents: Dict[int, sqlite3.Row],
    reuse_notes: Dict[int, sqlite3.Row],
) -> Dict[str, Any]:
    meta_extra = safe_load_json(passage["meta_json"], {})
    meta = {
        "source_exam": passage["source_exam"] or "",
        "year": str(passage["year"]) if passage["year"] else "",
        "level_tag": passage["level_tag"] or "",
        "topic": passage["topic"] or "",
        "word_count": str(passage["word_count"]) if passage["word_count"] else "",
        "text_type": passage["text_type"] or "",
    }
    if not isinstance(meta_extra, dict):
        meta_extra = {}

    text = {
        "passage": passage["passage_en"] or "",
        "jp_translation": passage["passage_jp"] or "",
    }

    structure = {
        "paragraph_roles": [
            {
                "p": r["p_index"],
                "role": r["role"] or "",
                "summary_en": r["summary_en"] or "",
                "summary_jp": r["summary_jp"] or "",
            }
            for r in paragraph_roles.get(passage["id"], [])
        ],
        "logic_relations": [
            {
                "type": r["type"] or "",
                "from_p": str(r["from_p"]) if r["from_p"] else "",
                "to_p": str(r["to_p"]) if r["to_p"] else "",
                "note": r["note"] or "",
            }
            for r in logic_relations.get(passage["id"], [])
        ],
    }

    grammar_analysis = [
        {
            "span_en": r["span_en"] or "",
            "tag_ver2": extract_tag_codes(parse_tag_json(r["tag_json"])),
            "explanation_jp": r["explanation_jp"] or "",
            "difficulty": r["difficulty"] or "",
        }
        for r in grammar_items.get(passage["id"], [])
    ]

    vocab_analysis = {
        "keywords": [
            {
                "word": r["word"] or "",
                "level": r["level"] or "",
                "note_jp": r["note_jp"] or "",
            }
            for r in vocab_keywords.get(passage["id"], [])
        ],
        "collocations": [
            {
                "expr": r["expr"] or "",
                "note_jp": r["note_jp"] or "",
            }
            for r in vocab_collocations.get(passage["id"], [])
        ],
    }

    intent_row = exam_intents.get(passage["id"])
    if intent_row:
        exam_intent = {
            "why_this_text": intent_row["why_this_text"] or "",
            "likely_question_types": safe_load_json(
                intent_row["likely_types_json"], []
            ),
        }
    else:
        exam_intent = {"why_this_text": "", "likely_question_types": []}

    reuse_row = reuse_notes.get(passage["id"])
    if reuse_row:
        reuse_notes_obj = {
            "avoid_next_time": {
                "grammar": safe_load_json(reuse_row["avoid_grammar_json"], []),
                "topic": safe_load_json(reuse_row["avoid_topic_json"], []),
            }
        }
    else:
        reuse_notes_obj = {"avoid_next_time": {"grammar": [], "topic": []}}

    return {
        "meta": meta,
        "text": text,
        "structure": structure,
        "grammar_analysis": grammar_analysis,
        "vocab_analysis": vocab_analysis,
        **({"questions": meta_extra["questions"]} if "questions" in meta_extra else {}),
        "related_sources": [],
        "exam_intent": exam_intent,
        "reuse_notes": reuse_notes_obj,
    }


def parse_filter_list(raw: str) -> List[str]:
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_passage_query(
    school_filters: List[str],
    level_tags: List[str],
    year_min: Optional[int],
    year_max: Optional[int],
    exact_sources: Optional[List[str]] = None,
) -> Tuple[str, List[Any]]:
    sql = "SELECT * FROM passages WHERE 1=1"
    params: List[Any] = []
    if school_filters:
        like_clauses = " OR ".join("source_exam LIKE ?" for _ in school_filters)
        sql += f" AND ({like_clauses})"
        params.extend([f"%{name}%" for name in school_filters])
    if level_tags:
        placeholders = ",".join("?" for _ in level_tags)
        sql += f" AND level_tag IN ({placeholders})"
        params.extend(level_tags)
    if year_min is not None:
        sql += " AND year >= ?"
        params.append(year_min)
    if year_max is not None:
        sql += " AND year <= ?"
        params.append(year_max)
    if exact_sources is not None:
        placeholders = ",".join("?" for _ in exact_sources)
        sql += f" AND source_exam IN ({placeholders})" if exact_sources else " AND 0"
        params.extend(exact_sources)
    sql += " ORDER BY id ASC"
    return sql, params


def normalize_download_filename(raw_name: str) -> str:
    name = Path((raw_name or "").strip()).name
    if not name:
        name = "english_kb_export.jsonl"
    if not name.lower().endswith(".jsonl"):
        name += ".jsonl"
    return name


def build_jsonl_filtered(
    db_path: str,
    school_filters: List[str],
    level_tags: List[str],
    year_min: Optional[int],
    year_max: Optional[int],
    include_legacy: bool = False,
    *,
    exact_sources: Optional[List[str]] = None,
) -> Tuple[int, bytes]:
    with closing(get_conn_for(db_path)) as conn, conn:
        conn.execute("BEGIN")
        sql, params = build_passage_query(school_filters, level_tags, year_min, year_max, exact_sources)
        passages = conn.execute(sql, params).fetchall()
        passage_ids = [row["id"] for row in passages]
        paragraph_roles = fetch_grouped(conn, "paragraph_roles", passage_ids, "p_index")
        logic_relations = fetch_grouped(conn, "logic_relations", passage_ids, "id")
        grammar_items = fetch_grouped(conn, "grammar_items", passage_ids, "id")
        vocab_keywords = fetch_grouped(conn, "vocab_keywords", passage_ids, "id")
        vocab_collocations = fetch_grouped(conn, "vocab_collocations", passage_ids, "id")
        exam_intents = fetch_single_map(conn, "exam_intents", passage_ids)
        reuse_notes = fetch_single_map(conn, "reuse_notes", passage_ids)

    lines: List[str] = []
    for passage in passages:
        obj = build_unified_json(
            passage,
            paragraph_roles,
            logic_relations,
            grammar_items,
            vocab_keywords,
            vocab_collocations,
            exam_intents,
            reuse_notes,
        )
        if not include_legacy:
            obj.pop("related_sources", None)
            obj.pop("reuse_notes", None)
        lines.append(json.dumps(obj, ensure_ascii=False))

    payload = "\n".join(lines)
    if lines:
        payload += "\n"
    return len(passages), payload.encode("utf-8")


@st.cache_data(show_spinner=False)
def load_passages(db_path: str) -> pd.DataFrame:
    conn = get_conn_for(db_path)
    df = pd.read_sql_query(
        """
        SELECT id, source_exam, year, level_tag, topic, text_type, word_count
        FROM passages
        ORDER BY year DESC, source_exam ASC
        """,
        conn,
    )
    conn.close()
    return df


@st.cache_data(show_spinner=False)
def load_all_tag_codes(db_path: str) -> List[str]:
    conn = get_conn_for(db_path)
    cur = conn.cursor()
    cur.execute("SELECT tag_json FROM grammar_items")
    codes: List[str] = []
    for (tag_json,) in cur.fetchall():
        codes.extend(normalize_tag_codes(tag_json))
    conn.close()
    return sorted(set(codes))


def load_passage_detail(passage_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT id, source_exam, year, level_tag, topic, text_type, word_count,
               passage_en, passage_jp, meta_json
        FROM passages
        WHERE id=?
        """,
        (passage_id,),
    )
    row = cur.fetchone()
    if not row:
        conn.close()
        return None

    passage = {
        "id": row["id"],
        "source_exam": row["source_exam"],
        "year": row["year"],
        "level_tag": row["level_tag"],
        "topic": row["topic"],
        "text_type": row["text_type"],
        "word_count": row["word_count"],
        "passage_en": row["passage_en"],
        "passage_jp": row["passage_jp"],
        "meta_json": safe_load_json(row["meta_json"], {}),
    }

    cur.execute(
        """
        SELECT span_en, tag_json, explanation_jp, difficulty
        FROM grammar_items
        WHERE passage_id=?
        ORDER BY id ASC
        """,
        (passage_id,),
    )
    grammar = []
    for span_en, tag_json, explanation_jp, difficulty in cur.fetchall():
        grammar.append(
            {
                "span_en": span_en,
                "tags": normalize_tag_codes(tag_json),
                "raw_tags": parse_tag_json(tag_json),
                "explanation_jp": explanation_jp,
                "difficulty": difficulty,
            }
        )

    cur.execute(
        """
        SELECT p_index, role, summary_en, summary_jp
        FROM paragraph_roles
        WHERE passage_id=?
        ORDER BY p_index ASC
        """,
        (passage_id,),
    )
    roles = [
        {"p": r[0], "role": r[1], "summary_en": r[2], "summary_jp": r[3]}
        for r in cur.fetchall()
    ]

    cur.execute(
        """
        SELECT type, from_p, to_p, note
        FROM logic_relations
        WHERE passage_id=?
        ORDER BY id ASC
        """,
        (passage_id,),
    )
    rels = [
        {"type": r[0], "from_p": r[1], "to_p": r[2], "note": r[3]}
        for r in cur.fetchall()
    ]

    cur.execute(
        """
        SELECT word, level, note_jp
        FROM vocab_keywords
        WHERE passage_id=?
        ORDER BY word ASC
        """,
        (passage_id,),
    )
    keywords = [{"word": r[0], "level": r[1], "note_jp": r[2]} for r in cur.fetchall()]

    cur.execute(
        """
        SELECT expr, note_jp
        FROM vocab_collocations
        WHERE passage_id=?
        ORDER BY expr ASC
        """,
        (passage_id,),
    )
    colls = [{"expr": r[0], "note_jp": r[1]} for r in cur.fetchall()]

    cur.execute(
        """
        SELECT why_this_text, likely_types_json
        FROM exam_intents
        WHERE passage_id=?
        """,
        (passage_id,),
    )
    intent_row = cur.fetchone()
    exam_intent = None
    if intent_row:
        why, likely_json = intent_row
        try:
            likely = json.loads(likely_json) if likely_json else []
        except Exception:
            likely = []
        exam_intent = {"why_this_text": why, "likely_question_types": likely}

    cur.execute(
        """
        SELECT avoid_grammar_json, avoid_topic_json
        FROM reuse_notes
        WHERE passage_id=?
        """,
        (passage_id,),
    )
    rn_row = cur.fetchone()
    reuse_notes = None
    if rn_row:
        ag, at = rn_row
        try:
            ag_list = json.loads(ag) if ag else []
        except Exception:
            ag_list = []
        try:
            at_list = json.loads(at) if at else []
        except Exception:
            at_list = []
        reuse_notes = {"avoid_next_time": {"grammar": ag_list, "topic": at_list}}

    conn.close()

    return {
        "passage": passage,
        "grammar_analysis": grammar,
        "structure": {"paragraph_roles": roles, "logic_relations": rels},
        "vocab_analysis": {"keywords": keywords, "collocations": colls},
        "exam_intent": exam_intent,
        "reuse_notes": reuse_notes,
    }


def load_unified_json(passage_id: int) -> Dict[str, Any]:
    conn = get_conn()
    cur = conn.cursor()
    p = cur.execute("SELECT * FROM passages WHERE id=?", (passage_id,)).fetchone()
    if not p:
        conn.close()
        raise ValueError("本文が見つかりません。")

    meta = {
        "source_exam": p["source_exam"] or "",
        "year": str(p["year"]) if p["year"] is not None else "",
        "level_tag": p["level_tag"] or "",
        "topic": p["topic"] or "",
        "word_count": str(p["word_count"]) if p["word_count"] is not None else "",
        "text_type": p["text_type"] or "",
    }
    meta_extra = safe_load_json(p["meta_json"], {})
    if not isinstance(meta_extra, dict):
        meta_extra = {}

    text = {"passage": p["passage_en"] or "", "jp_translation": p["passage_jp"] or ""}

    roles = cur.execute(
        """
        SELECT p_index as p, role, summary_en, summary_jp
        FROM paragraph_roles
        WHERE passage_id=?
        ORDER BY p_index
        """,
        (passage_id,),
    ).fetchall()
    paragraph_roles = [
        {
            "p": r["p"],
            "role": r["role"] or "",
            "summary_en": r["summary_en"] or "",
            "summary_jp": r["summary_jp"] or "",
        }
        for r in roles
    ]

    rels = cur.execute(
        """
        SELECT type, from_p, to_p, note
        FROM logic_relations
        WHERE passage_id=?
        """,
        (passage_id,),
    ).fetchall()
    logic_relations = [
        {
            "type": r["type"] or "",
            "from_p": str(r["from_p"]) if r["from_p"] is not None else "",
            "to_p": str(r["to_p"]) if r["to_p"] is not None else "",
            "note": r["note"] or "",
        }
        for r in rels
    ]

    gitems = cur.execute(
        """
        SELECT span_en, tag_json, explanation_jp, difficulty
        FROM grammar_items
        WHERE passage_id=?
        """,
        (passage_id,),
    ).fetchall()
    grammar_analysis = []
    for g in gitems:
        grammar_analysis.append(
            {
                "span_en": g["span_en"] or "",
                "tag_ver2": parse_tag_json(g["tag_json"]),
                "explanation_jp": g["explanation_jp"] or "",
                "difficulty": g["difficulty"] or "",
            }
        )

    kws = cur.execute(
        """
        SELECT word, level, note_jp
        FROM vocab_keywords
        WHERE passage_id=?
        ORDER BY id
        """,
        (passage_id,),
    ).fetchall()
    keywords = [
        {"word": k["word"], "level": k["level"] or "", "note_jp": k["note_jp"] or ""}
        for k in kws
    ]

    cols = cur.execute(
        """
        SELECT expr, note_jp
        FROM vocab_collocations
        WHERE passage_id=?
        ORDER BY id
        """,
        (passage_id,),
    ).fetchall()
    collocations = [
        {"expr": c["expr"], "note_jp": c["note_jp"] or ""} for c in cols
    ]

    vocab_analysis = {"keywords": keywords, "collocations": collocations}

    ei = cur.execute(
        "SELECT why_this_text, likely_types_json FROM exam_intents WHERE passage_id=?",
        (passage_id,),
    ).fetchone()
    if ei:
        try:
            likely = json.loads(ei["likely_types_json"]) if ei["likely_types_json"] else []
        except Exception:
            likely = []
        exam_intent = {"why_this_text": ei["why_this_text"] or "", "likely_question_types": likely}
    else:
        exam_intent = {"why_this_text": "", "likely_question_types": []}

    rn = cur.execute(
        "SELECT avoid_grammar_json, avoid_topic_json FROM reuse_notes WHERE passage_id=?",
        (passage_id,),
    ).fetchone()
    if rn:
        try:
            ag = json.loads(rn["avoid_grammar_json"]) if rn["avoid_grammar_json"] else []
        except Exception:
            ag = []
        try:
            at = json.loads(rn["avoid_topic_json"]) if rn["avoid_topic_json"] else []
        except Exception:
            at = []
        reuse_notes = {"avoid_next_time": {"grammar": ag, "topic": at}}
    else:
        reuse_notes = {"avoid_next_time": {"grammar": [], "topic": []}}

    conn.close()

    return {
        "meta": meta,
        "text": text,
        "structure": {"paragraph_roles": paragraph_roles, "logic_relations": logic_relations},
        "grammar_analysis": grammar_analysis,
        "vocab_analysis": vocab_analysis,
        **({"questions": meta_extra["questions"]} if "questions" in meta_extra else {}),
        "related_sources": [],
        "exam_intent": exam_intent,
        "reuse_notes": reuse_notes,
    }


def insert_children(cur: sqlite3.Cursor, passage_id: int, obj: Dict[str, Any]) -> None:
    structure = obj.get("structure", {}) or {}
    for pr in structure.get("paragraph_roles", []) or []:
        cur.execute(
            """
            INSERT INTO paragraph_roles
                (passage_id, p_index, role, summary_en, summary_jp)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                passage_id,
                pr.get("p"),
                pr.get("role"),
                pr.get("summary_en"),
                pr.get("summary_jp"),
            ),
        )

    for rel in structure.get("logic_relations", []) or []:
        cur.execute(
            """
            INSERT INTO logic_relations
                (passage_id, type, from_p, to_p, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                passage_id,
                rel.get("type"),
                rel.get("from_p") or None,
                rel.get("to_p") or None,
                rel.get("note"),
            ),
        )

    for g in obj.get("grammar_analysis", []) or []:
        span_en = g.get("span_en")
        if not span_en:
            continue
        tag_json = json.dumps(g.get("tag_ver2", []), ensure_ascii=False)
        cur.execute(
            """
            INSERT INTO grammar_items
                (passage_id, span_en, tag_json, explanation_jp, difficulty)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                passage_id,
                span_en,
                tag_json,
                g.get("explanation_jp"),
                g.get("difficulty"),
            ),
        )

    vocab = obj.get("vocab_analysis", {}) or {}
    for kw in vocab.get("keywords", []) or []:
        if not kw.get("word"):
            continue
        cur.execute(
            """
            INSERT INTO vocab_keywords
                (passage_id, word, level, note_jp)
            VALUES (?, ?, ?, ?)
            """,
            (
                passage_id,
                kw.get("word"),
                kw.get("level"),
                kw.get("note_jp"),
            ),
        )

    for col in vocab.get("collocations", []) or []:
        if not col.get("expr"):
            continue
        cur.execute(
            """
            INSERT INTO vocab_collocations
                (passage_id, expr, note_jp)
            VALUES (?, ?, ?)
            """,
            (
                passage_id,
                col.get("expr"),
                col.get("note_jp"),
            ),
        )

    exam_intent = obj.get("exam_intent", {}) or {}
    if exam_intent:
        likely_json = json.dumps(
            exam_intent.get("likely_question_types", []), ensure_ascii=False
        )
        cur.execute(
            """
            INSERT INTO exam_intents
                (passage_id, why_this_text, likely_types_json)
            VALUES (?, ?, ?)
            """,
            (
                passage_id,
                exam_intent.get("why_this_text"),
                likely_json,
            ),
        )

    reuse_notes = obj.get("reuse_notes", {}) or {}
    avoid = reuse_notes.get("avoid_next_time", {}) or {}
    if avoid:
        avoid_grammar_json = json.dumps(avoid.get("grammar", []), ensure_ascii=False)
        avoid_topic_json = json.dumps(avoid.get("topic", []), ensure_ascii=False)
        cur.execute(
            """
            INSERT INTO reuse_notes
                (passage_id, avoid_grammar_json, avoid_topic_json)
            VALUES (?, ?, ?)
            """,
            (passage_id, avoid_grammar_json, avoid_topic_json),
        )


def strict_json_loads(value: str):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError(f"JSONキーが重複しています: {key}")
            result[key] = item
        return result
    def invalid(value):
        raise ValueError(f"JSONで使用できない値です: {value}")
    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


def validate_import(obj):
    if not isinstance(obj, dict):
        raise ValueError("1件のJSONオブジェクトを入力してください。")
    # Legacy UI fields remain supported, but unrelated extra keys are rejected.
    core = {k: v for k, v in obj.items() if k not in ("related_sources", "reuse_notes")}
    errors = analysis_errors(core)
    if errors:
        raise ValueError("JSONの構造が不正です: " + "; ".join(errors[:8]))
    if obj.get("related_sources"):
        raise ValueError("related_sources の非空データは保存できません。別ファイルで保持してください。")
    for label, entries, key in [("段落", obj["structure"]["paragraph_roles"], "p"),
                                ("語彙", obj["vocab_analysis"]["keywords"], "word"),
                                ("連語", obj["vocab_analysis"]["collocations"], "expr")]:
        values = [x[key] for x in entries]
        if len(set(values)) != len(values):
            raise ValueError(label + "の重複があります。")
    for key in ("year", "word_count"):
        value = obj["meta"][key]
        if value and (not value.isascii() or not value.isdigit()):
            raise ValueError(f"meta.{key} は数字または空文字列にしてください。")
    if obj["meta"]["year"] and len(obj["meta"]["year"]) != 4:
        raise ValueError("年度は西暦4桁にしてください。")


def insert_or_update_unified_json(
    obj: Dict[str, Any],
    passage_id: Optional[int],
    replace_if_exists: bool,
    *,
    analysis_review: Optional[str] = None,
) -> Tuple[int, bool]:
    validate_import(obj)
    meta = obj.get("meta", {}) or {}
    text = obj.get("text", {}) or {}

    passage_en = text.get("passage", "")
    if not passage_en.strip():
        raise ValueError("text.passage が空です。")

    year_val = coerce_int(meta.get("year"))
    word_count_val = coerce_int(meta.get("word_count"))
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()

        was_update = False
        if passage_id:
            cur.execute("SELECT id FROM passages WHERE id=?", (passage_id,))
            if not cur.fetchone():
                raise ValueError("passage_id が見つかりません。")
            conflict = cur.execute("SELECT id FROM passages WHERE source_exam IS ? AND year IS ? AND topic IS ? AND text_type IS ? AND id <> ?", (meta.get("source_exam"), year_val, meta.get("topic"), meta.get("text_type"), passage_id)).fetchone()
            if conflict:
                raise ValueError("同じメタ情報の別レコードが存在します。")
            was_update = True
        else:
            cur.execute(
                """
                SELECT id FROM passages
                WHERE source_exam IS ?
                  AND year IS ?
                  AND topic IS ?
                  AND text_type IS ?
                """,
                (
                    meta.get("source_exam"),
                    year_val,
                    meta.get("topic"),
                    meta.get("text_type"),
                ),
            )
            row = cur.fetchone()
            if row and not replace_if_exists:
                raise ValueError("同じ出典・年度・テーマ・文章タイプが存在します。上書き指定かメタ情報を変更してください。")
            if row:
                passage_id = row["id"]
                was_update = True

        stored_meta = dict(meta)
        if "questions" in obj:
            stored_meta["questions"] = obj["questions"]
        if was_update:
            row = cur.execute("SELECT meta_json FROM passages WHERE id=?", (passage_id,)).fetchone()
            previous = safe_load_json(row["meta_json"], {})
            if isinstance(previous, dict) and "analysis_review" in previous:
                stored_meta["analysis_review"] = previous["analysis_review"]
            if isinstance(previous, dict) and "questions" in previous and "questions" not in obj:
                preserved = dict(obj, questions=previous["questions"])
                validate_import(preserved)
                stored_meta["questions"] = previous["questions"]
        if analysis_review is not None:
            stored_meta["analysis_review"] = analysis_review
        meta_json = json.dumps(stored_meta, ensure_ascii=False)

        if was_update:
            cur.execute(
                """
                UPDATE passages SET
                    source_exam=?,
                    year=?,
                    level_tag=?,
                    topic=?,
                    text_type=?,
                    word_count=?,
                    meta_json=?,
                    passage_en=?,
                    passage_jp=?
                WHERE id=?
                """,
                (
                    meta.get("source_exam"),
                    year_val,
                    meta.get("level_tag"),
                    meta.get("topic"),
                    meta.get("text_type"),
                    word_count_val,
                    meta_json,
                    passage_en,
                    text.get("jp_translation", ""),
                    passage_id,
                ),
            )
            for table in [
                "paragraph_roles",
                "logic_relations",
                "grammar_items",
                "vocab_keywords",
                "vocab_collocations",
                "exam_intents",
                "reuse_notes",
            ]:
                cur.execute(f"DELETE FROM {table} WHERE passage_id=?", (passage_id,))
            insert_children(cur, passage_id, obj)
        else:
            cur.execute(
                """
                INSERT INTO passages
                    (source_exam, year, level_tag, topic, text_type, word_count,
                     meta_json, passage_en, passage_jp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meta.get("source_exam"),
                    year_val,
                    meta.get("level_tag"),
                    meta.get("topic"),
                    meta.get("text_type"),
                    word_count_val,
                    meta_json,
                    passage_en,
                    text.get("jp_translation", ""),
                ),
            )
            passage_id = cur.lastrowid
            insert_children(cur, passage_id, obj)

        return int(passage_id), was_update


def delete_passage(passage_id: int) -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM passages WHERE id=?", (passage_id,))
    conn.commit()
    conn.close()


def search_grammar_snippets(
    tag_codes: List[str],
    level_tag: str,
    source_exam: str,
    year: str,
    text_type: str,
    keyword: str,
) -> List[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()

    sql = """
        SELECT g.passage_id, g.span_en, g.tag_json, g.explanation_jp, g.difficulty,
               p.source_exam, p.year, p.level_tag, p.topic, p.text_type
        FROM grammar_items g
        JOIN passages p ON p.id = g.passage_id
        WHERE 1=1
    """
    params: List[Any] = []
    if level_tag != ALL_OPTION:
        sql += " AND p.level_tag = ?"
        params.append(level_tag)
    if source_exam != ALL_OPTION:
        sql += " AND p.source_exam = ?"
        params.append(source_exam)
    if year != ALL_OPTION:
        sql += " AND p.year = ?"
        params.append(year)
    if text_type != ALL_OPTION:
        sql += " AND p.text_type = ?"
        params.append(text_type)

    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()

    keyword_lower = keyword.strip().lower()
    results = []
    for row in rows:
        codes = normalize_tag_codes(row["tag_json"])
        if tag_codes and not set(codes).intersection(tag_codes):
            continue
        if keyword_lower:
            span_text = (row["span_en"] or "").lower()
            exp_text = (row["explanation_jp"] or "").lower()
            if keyword_lower not in span_text and keyword_lower not in exp_text:
                continue
        results.append(
            {
                "passage_id": row["passage_id"],
                "span_en": row["span_en"],
                "tag_codes": codes,
                "explanation_jp": row["explanation_jp"],
                "difficulty": row["difficulty"],
                "source_exam": row["source_exam"],
                "year": row["year"],
                "level_tag": row["level_tag"],
                "topic": row["topic"],
                "text_type": row["text_type"],
            }
        )

    return results


def main():
    st.set_page_config(page_title="UESI 入試英語解析", layout="wide")
    st.title("UESI 入試英語解析")
    if "save_notice" in st.session_state:
        st.success(st.session_state.pop("save_notice"))

    if "db_path" not in st.session_state:
        st.session_state["db_path"] = DB_PATH

    if "pending_db_path" in st.session_state:
        st.session_state["db_path"] = st.session_state.pop("pending_db_path")
        st.session_state["db_select"] = st.session_state["db_path"]
    db_path = get_db_path()
    df = load_passages(db_path)

    with st.sidebar:
        st.header("データベース")
        db_dir = Path(DB_DIR)
        db_dir.mkdir(parents=True, exist_ok=True)

        available_paths = list(dict.fromkeys([Path(DB_PATH), *sorted(db_dir.glob("*.sqlite"))]))
        current_path = Path(get_db_path())
        if current_path not in available_paths:
            available_paths.append(current_path)

        labels = [str(p) for p in available_paths]
        try:
            default_index = labels.index(str(current_path))
        except ValueError:
            default_index = 0

        selected_label = st.selectbox(
            "使用するDB",
            labels,
            index=None if "db_select" in st.session_state else default_index,
            key="db_select",
        )
        selected_path = selected_label or str(current_path)
        if selected_path != get_db_path():
            st.session_state["db_path"] = selected_path
            refresh_db_views()
            st.rerun()

        if st.button("DBを再読み込み", key="sidebar_reload_db"):
            refresh_db_views()
            st.rerun()

        new_db_name = st.text_input("新規DB名", "my_kb.sqlite", key="new_db_name")
        if st.button("空のDBを作成", key="create_db"):
            name = Path(new_db_name).name.strip()
            if not name:
                st.error("DB名が空です。")
            else:
                if not name.endswith(".sqlite"):
                    name = f"{name}.sqlite"
                new_path = db_dir / name
                if new_path.exists():
                    st.error("同名のDBが既に存在します。")
                else:
                    create_empty_db(new_path)
                    st.session_state["pending_db_path"] = str(new_path)
                    refresh_db_views()
                    st.success(f"作成しました: {new_path}")
                    st.rerun()

        st.header("絞り込み")
        if df.empty:
            level_choices = [ALL_OPTION]
            exam_choices = [ALL_OPTION]
            year_choices = [ALL_OPTION]
            type_choices = [ALL_OPTION]
        else:
            level_choices = [ALL_OPTION] + sorted(df["level_tag"].dropna().unique().tolist())
            exam_choices = [ALL_OPTION] + sorted(df["source_exam"].dropna().unique().tolist())
            year_choices = [ALL_OPTION] + sorted(
                df["year"].dropna().unique().tolist(), reverse=True
            )
            type_choices = [ALL_OPTION] + sorted(df["text_type"].dropna().unique().tolist())

        level_sel = st.selectbox("レベルタグ", level_choices)
        exam_sel = st.selectbox("学校名/入試名", exam_choices)
        year_sel = st.selectbox("年度", year_choices)
        type_sel = st.selectbox("文章タイプ", type_choices)
        keyword = st.text_input("キーワード/テーマ/タグ")

    if df.empty:
        st.warning("データがありません。JSONを追加してください。")

    filtered = df.copy()
    if level_sel != ALL_OPTION:
        filtered = filtered[filtered["level_tag"] == level_sel]
    if exam_sel != ALL_OPTION:
        filtered = filtered[filtered["source_exam"] == exam_sel]
    if year_sel != ALL_OPTION:
        filtered = filtered[filtered["year"] == year_sel]
    if type_sel != ALL_OPTION:
        filtered = filtered[filtered["text_type"] == type_sel]
    if keyword.strip():
        key = keyword.strip().lower()
        mask = (
            filtered["source_exam"].fillna("").str.lower().str.contains(key, regex=False)
            | filtered["topic"].fillna("").str.lower().str.contains(key, regex=False)
            | filtered["text_type"].fillna("").str.lower().str.contains(key, regex=False)
            | filtered["level_tag"].fillna("").str.lower().str.contains(key, regex=False)
        )
        filtered = filtered[mask]

    tab_start, tab_browse, tab_workflows, tab_new, tab_edit, tab_grammar, tab_vocab, tab_export = st.tabs(
        [
            "スタート",
            "閲覧",
            "AI連携",
            "新規解析(JSON)",
            "DB編集",
            "文法抜粋",
            "語彙一覧",
            "JSONL書き出し",
        ]
    )

    with tab_start:
        st.subheader("登録済み入試一覧")
        st.caption("サイドバーのフィルタで一覧を絞り込めます。")

        if filtered.empty:
            st.info("現在の条件では入試が見つかりません。")
        else:
            exam_list = (
                filtered.groupby("source_exam", dropna=False)
                .agg(
                    year=("year", "max"),
                    level_tag=("level_tag", lambda s: ", ".join(sorted({str(x) for x in s if pd.notna(x)}))),
                    passages=("id", "count"),
                )
                .reset_index()
                .sort_values(["year", "source_exam"], ascending=[False, True])
            )
            st.dataframe(exam_list, height=500, width="stretch")

    with tab_browse:
        col_left, col_right = st.columns([0.42, 0.58], gap="large")

        with col_left:
            st.subheader("パッセージ一覧")
            st.caption(f"該当 {len(filtered)} 件")
            show_cols = [
                "id",
                "year",
                "source_exam",
                "level_tag",
                "topic",
                "text_type",
                "word_count",
            ]
            st.dataframe(filtered[show_cols], height=600, width="stretch")

            passage_ids = filtered["id"].tolist()
            selected_id = None
            if not passage_ids:
                st.warning("該当するパッセージがありません。")
            else:
                selected_id = st.selectbox("本文IDを選択", passage_ids)

        with col_right:
            if not passage_ids:
                st.info("該当するパッセージがありません。")
                detail = None
            else:
                detail = load_passage_detail(int(selected_id))
                if not detail:
                    st.warning("詳細を取得できませんでした。")
                    detail = None

            if detail:
                p = detail["passage"]
                st.subheader(
                    f"#{p['id']} | {p['source_exam']} ({p['year'] or '年度不明'}) | {p['level_tag']}"
                )
                if isinstance(p["meta_json"], dict) and p["meta_json"].get("analysis_review") == "unreviewed":
                    st.caption("解析の確認状態　未監査")
                st.write(
                    f"テーマ: {p['topic']}  \n"
                    f"文章タイプ: {p['text_type']}  \n"
                    f"語数: {p['word_count']}"
                )

                tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
                    [
                        "英文",
                        "和訳",
                        "文法",
                        "構造",
                        "語彙",
                        "出題意図",
                    ]
                )

                with tab1:
                    st.text_area("英文", p["passage_en"], height=300)

                with tab2:
                    st.text_area("和訳", p["passage_jp"] or "", height=300)

                with tab3:
                    st.markdown("文法項目")
                    g_items = detail["grammar_analysis"]
                    if not g_items:
                        st.info("文法項目がありません。")
                    else:
                        for i, g in enumerate(g_items, start=1):
                            st.markdown(f"{i}. {g['span_en']}")
                            st.write(
                                f"タグ: {', '.join(g['tags']) if g['tags'] else 'なし'}"
                            )
                            if g["explanation_jp"]:
                                st.write(g["explanation_jp"])
                            st.write(f"難易度: {g['difficulty']}")
                            st.divider()

                with tab4:
                    st.markdown("段落の役割")
                    roles = detail["structure"]["paragraph_roles"]
                    if roles:
                        st.dataframe(pd.DataFrame(roles), width="stretch")
                    else:
                        st.info("段落の役割がありません。")

                    st.markdown("論理関係")
                    rels = detail["structure"]["logic_relations"]
                    if rels:
                        st.dataframe(pd.DataFrame(rels), width="stretch")
                    else:
                        st.info("論理関係がありません。")

                with tab5:
                    st.markdown("キーワード")
                    kws = detail["vocab_analysis"]["keywords"]
                    if kws:
                        st.dataframe(pd.DataFrame(kws), width="stretch")
                    else:
                        st.info("キーワードがありません。")

                    st.markdown("コロケーション")
                    colls = detail["vocab_analysis"]["collocations"]
                    if colls:
                        st.dataframe(pd.DataFrame(colls), width="stretch")
                    else:
                        st.info("コロケーションがありません。")

                with tab6:
                    ei = detail["exam_intent"]
                    if ei:
                        st.markdown("出題意図")
                        st.write(ei["why_this_text"])
                        st.markdown("想定設問タイプ")
                        st.write(ei["likely_question_types"])
                    else:
                        st.info("出題意図がありません。")

                if isinstance(p["meta_json"], dict) and p["meta_json"].get("questions"):
                    with st.expander("画像から読み取った設問・解法"):
                        st.json(p["meta_json"]["questions"])
                rn = detail["reuse_notes"]
                if rn:
                    st.markdown("再利用メモ")
                    st.write(rn)

    with tab_workflows:
        def export_selected(sources, levels):
            return build_jsonl_filtered(db_path, [], levels, None, None, exact_sources=sources)[1]

        def save_analysis(payload):
            passage_id, _ = insert_or_update_unified_json(
                payload, None, False, analysis_review="unreviewed"
            )
            refresh_db_views()
            st.session_state["save_notice"] = f"未監査の解析を登録しました。本文ID {passage_id}"
            st.rerun()

        render_workflows(db_path, [name for name in exam_choices[1:] if name.strip()],
                         export_selected, save_analysis, level_choices[1:])

    with tab_new:
        st.subheader("新規JSONの追加/更新")

        target_id_raw = st.text_input("更新対象の passage_id（任意）", "")
        replace_if_exists = st.checkbox(
            "source_exam/year/topic/text_type が一致する場合は上書き", value=True
        )
        json_text = st.text_area("入力JSON", height=400)
        if st.button("保存"):
            try:
                payload = strict_json_loads(json_text)
                target_id = coerce_int(target_id_raw)
                if target_id_raw.strip() and (target_id is None or target_id < 1):
                    raise ValueError("更新対象IDは正の整数にしてください。")
                passage_id, was_update = insert_or_update_unified_json(
                    payload, target_id, replace_if_exists
                )
                refresh_db_views()
                mode = "更新" if was_update else "追加"
                st.session_state["save_notice"] = f"JSONを保存しました（{mode}）。passage_id = {passage_id}"
                st.rerun()
            except Exception as exc:
                st.error(f"保存に失敗しました: {exc}")

    with tab_edit:
        st.subheader("DBエディタ")
        if df.empty:
            st.info("まだデータがありません。『新規解析』でJSONを追加してください。")
        else:
            all_ids = df["id"].tolist()
            selected_edit_id = st.selectbox("本文ID", all_ids)
            reload_clicked = st.button("選択中データを再読み込み", key="edit_reload_selected")

            if (
                reload_clicked
                or st.session_state.get("edit_current_id") != selected_edit_id
            ):
                clear_editor_state()
                try:
                    payload = load_unified_json(int(selected_edit_id))
                    st.session_state["edit_current_id"] = selected_edit_id
                    st.session_state["edit_meta"] = payload.get("meta", {})
                    st.session_state["edit_text"] = payload.get("text", {})
                    st.session_state["edit_roles"] = payload.get("structure", {}).get(
                        "paragraph_roles", []
                    )
                    st.session_state["edit_rels"] = payload.get("structure", {}).get(
                        "logic_relations", []
                    )
                    st.session_state["edit_grammar"] = payload.get("grammar_analysis", [])
                    st.session_state["edit_keywords"] = payload.get("vocab_analysis", {}).get(
                        "keywords", []
                    )
                    st.session_state["edit_collocations"] = payload.get(
                        "vocab_analysis", {}
                    ).get("collocations", [])
                    st.session_state["edit_exam_intent"] = payload.get("exam_intent", {})
                    st.session_state["edit_questions"] = payload.get("questions")
                    st.session_state["edit_reuse_notes"] = payload.get(
                        "reuse_notes", {"avoid_next_time": {"grammar": [], "topic": []}}
                    )
                except Exception as exc:
                    st.error(f"読み込みに失敗しました: {exc}")
                    st.stop()

            meta = st.session_state.get("edit_meta", {})
            text = st.session_state.get("edit_text", {})
            roles = st.session_state.get("edit_roles", [])
            rels = st.session_state.get("edit_rels", [])
            grammar_items = st.session_state.get("edit_grammar", [])
            keywords = st.session_state.get("edit_keywords", [])
            collocations = st.session_state.get("edit_collocations", [])
            exam_intent = st.session_state.get("edit_exam_intent", {})
            reuse_notes = st.session_state.get("edit_reuse_notes", {"avoid_next_time": {"grammar": [], "topic": []}})

            col_meta, col_text = st.columns([1, 1])
            with col_meta:
                st.markdown("メタ情報")
                meta["source_exam"] = st.text_input(
                    "出題元 (source_exam)", meta.get("source_exam", ""), key=f"edit_source_exam_{selected_edit_id}"
                )
                meta["year"] = st.text_input(
                    "年度 (year)", str(meta.get("year", "")), key=f"edit_year_{selected_edit_id}"
                )
                meta["level_tag"] = st.text_input(
                    "レベルタグ (level_tag)", meta.get("level_tag", ""), key=f"edit_level_tag_{selected_edit_id}"
                )
                meta["topic"] = st.text_input(
                    "テーマ (topic)", meta.get("topic", ""), key=f"edit_topic_{selected_edit_id}"
                )
                meta["word_count"] = st.text_input(
                    "語数 (word_count)",
                    str(meta.get("word_count", "")),
                    key=f"edit_word_count_{selected_edit_id}",
                )
                meta["text_type"] = st.text_input(
                    "文章タイプ (text_type)", meta.get("text_type", ""), key=f"edit_text_type_{selected_edit_id}"
                )

            with col_text:
                st.markdown("本文")
                text["passage"] = st.text_area(
                    "英文 (passage_en)",
                    text.get("passage", ""),
                    height=200,
                    key=f"edit_passage_{selected_edit_id}",
                )
                text["jp_translation"] = st.text_area(
                    "和訳 (passage_jp)",
                    text.get("jp_translation", ""),
                    height=200,
                    key=f"edit_passage_jp_{selected_edit_id}",
                )

            with st.expander("構造", expanded=False):
                st.markdown("段落の役割")
                if st.button("段落の役割を追加", key=f"add_role_{selected_edit_id}"):
                    roles.append({"p": len(roles) + 1, "role": "", "summary_en": "", "summary_jp": ""})
                for i, pr in enumerate(roles):
                    c1, c2, c3 = st.columns([1, 4, 1])
                    with c1:
                        pr["p"] = st.number_input(
                            f"段落番号 (p) #{i + 1}",
                            min_value=1,
                            step=1,
                            value=int(pr.get("p", i + 1)),
                            key=f"edit_role_p_{selected_edit_id}_{i}",
                        )
                    with c2:
                        pr["role"] = st.text_input(
                            f"役割 (role) #{i + 1}",
                            pr.get("role", ""),
                            key=f"edit_role_role_{selected_edit_id}_{i}",
                        )
                    with c3:
                        if st.button("削除", key=f"del_role_{selected_edit_id}_{i}"):
                            roles.pop(i)
                            clear_indexed_widgets("edit_role_")
                            st.rerun()
                    pr["summary_en"] = st.text_input(
                        f"要約(英) (summary_en) #{i + 1}",
                        pr.get("summary_en", ""),
                        key=f"edit_role_summary_en_{selected_edit_id}_{i}",
                    )
                    pr["summary_jp"] = st.text_input(
                        f"要約(日) (summary_jp) #{i + 1}",
                        pr.get("summary_jp", ""),
                        key=f"edit_role_summary_jp_{selected_edit_id}_{i}",
                    )

                st.markdown("論理関係")
                if st.button("論理関係を追加", key=f"add_rel_{selected_edit_id}"):
                    rels.append({"type": "", "from_p": "", "to_p": "", "note": ""})
                for i, rel in enumerate(rels):
                    d1, d2, d3, d4, d5 = st.columns([2, 1, 1, 4, 1])
                    with d1:
                        rel["type"] = st.text_input(
                            f"関係タイプ (type) #{i + 1}",
                            rel.get("type", ""),
                            key=f"edit_rel_type_{selected_edit_id}_{i}",
                        )
                    with d2:
                        rel["from_p"] = st.text_input(
                            f"開始段落 (from_p) #{i + 1}",
                            str(rel.get("from_p", "")),
                            key=f"edit_rel_from_{selected_edit_id}_{i}",
                        )
                    with d3:
                        rel["to_p"] = st.text_input(
                            f"終了段落 (to_p) #{i + 1}",
                            str(rel.get("to_p", "")),
                            key=f"edit_rel_to_{selected_edit_id}_{i}",
                        )
                    with d4:
                        rel["note"] = st.text_input(
                            f"注記 (note) #{i + 1}",
                            rel.get("note", ""),
                            key=f"edit_rel_note_{selected_edit_id}_{i}",
                        )
                    with d5:
                        if st.button("削除", key=f"del_rel_{selected_edit_id}_{i}"):
                            rels.pop(i)
                            clear_indexed_widgets("edit_rel_")
                            st.rerun()

            with st.expander("文法", expanded=False):
                if st.button("文法項目を追加", key=f"add_grammar_{selected_edit_id}"):
                    grammar_items.append(
                        {"span_en": "", "tag_ver2": [], "explanation_jp": "", "difficulty": ""}
                    )
                for i, g in enumerate(grammar_items):
                    st.markdown(f"項目 {i + 1}")
                    g["span_en"] = st.text_area(
                        f"該当箇所 (span_en) #{i + 1}",
                        g.get("span_en", ""),
                        height=60,
                        key=f"edit_grammar_span_{selected_edit_id}_{i}",
                    )
                    tags_value = ", ".join(g.get("tag_ver2", []))
                    tags_value = st.text_input(
                        f"文法タグ (tag_ver2) #{i + 1}（カンマ区切り）",
                        tags_value,
                        key=f"edit_grammar_tags_{selected_edit_id}_{i}",
                    )
                    g["tag_ver2"] = [t.strip() for t in tags_value.split(",") if t.strip()]
                    g["explanation_jp"] = st.text_area(
                        f"解説 (explanation_jp) #{i + 1}",
                        g.get("explanation_jp", ""),
                        height=80,
                        key=f"edit_grammar_exp_{selected_edit_id}_{i}",
                    )
                    g["difficulty"] = st.text_input(
                        f"難易度 (difficulty) #{i + 1}",
                        g.get("difficulty", ""),
                        key=f"edit_grammar_diff_{selected_edit_id}_{i}",
                    )
                    if st.button("削除", key=f"del_grammar_{selected_edit_id}_{i}"):
                        grammar_items.pop(i)
                        clear_indexed_widgets("edit_grammar_")
                        st.rerun()

            with st.expander("語彙", expanded=False):
                st.markdown("キーワード")
                if st.button("キーワードを追加", key=f"add_keyword_{selected_edit_id}"):
                    keywords.append({"word": "", "level": "", "note_jp": ""})
                for i, kw in enumerate(keywords):
                    c1, c2, c3, c4 = st.columns([2, 1, 4, 1])
                    with c1:
                        kw["word"] = st.text_input(
                            f"語 (word) #{i + 1}",
                            kw.get("word", ""),
                            key=f"edit_kw_word_{selected_edit_id}_{i}",
                        )
                    with c2:
                        kw["level"] = st.text_input(
                            f"レベル (level) #{i + 1}",
                            kw.get("level", ""),
                            key=f"edit_kw_level_{selected_edit_id}_{i}",
                        )
                    with c3:
                        kw["note_jp"] = st.text_input(
                            f"注記 (note_jp) #{i + 1}",
                            kw.get("note_jp", ""),
                            key=f"edit_kw_note_{selected_edit_id}_{i}",
                        )
                    with c4:
                        if st.button("削除", key=f"del_kw_{selected_edit_id}_{i}"):
                            keywords.pop(i)
                            clear_indexed_widgets("edit_kw_")
                            st.rerun()

                st.markdown("コロケーション")
                if st.button("コロケーションを追加", key=f"add_coll_{selected_edit_id}"):
                    collocations.append({"expr": "", "note_jp": ""})
                for i, col in enumerate(collocations):
                    d1, d2, d3 = st.columns([3, 5, 1])
                    with d1:
                        col["expr"] = st.text_input(
                            f"表現 (expr) #{i + 1}",
                            col.get("expr", ""),
                            key=f"edit_coll_expr_{selected_edit_id}_{i}",
                        )
                    with d2:
                        col["note_jp"] = st.text_input(
                            f"注記 (note_jp) #{i + 1}",
                            col.get("note_jp", ""),
                            key=f"edit_coll_note_{selected_edit_id}_{i}",
                        )
                    with d3:
                        if st.button("削除", key=f"del_coll_{selected_edit_id}_{i}"):
                            collocations.pop(i)
                            clear_indexed_widgets("edit_coll_")
                            st.rerun()

            with st.expander("出題意図 / 再利用メモ", expanded=False):
                exam_intent["why_this_text"] = st.text_area(
                    "出題意図 (why_this_text)",
                    exam_intent.get("why_this_text", ""),
                    height=120,
                    key=f"edit_intent_why_{selected_edit_id}",
                )
                likely_text = list_to_multiline(exam_intent.get("likely_question_types", []))
                likely_text = st.text_area(
                    "想定設問タイプ (likely_question_types) 1行1項目",
                    likely_text,
                    height=120,
                    key=f"edit_intent_likely_{selected_edit_id}",
                )
                exam_intent["likely_question_types"] = parse_list_field(likely_text)

                avoid = reuse_notes.get("avoid_next_time", {}) or {}
                avoid_grammar = list_to_multiline(avoid.get("grammar", []))
                avoid_topic = list_to_multiline(avoid.get("topic", []))
                avoid_grammar = st.text_area(
                    "次回避けたい文法 (avoid_next_time.grammar) 1行1項目",
                    avoid_grammar,
                    height=120,
                    key=f"edit_avoid_grammar_{selected_edit_id}",
                )
                avoid_topic = st.text_area(
                    "次回避けたいテーマ (avoid_next_time.topic) 1行1項目",
                    avoid_topic,
                    height=120,
                    key=f"edit_avoid_topic_{selected_edit_id}",
                )
                reuse_notes["avoid_next_time"] = {
                    "grammar": parse_list_field(avoid_grammar),
                    "topic": parse_list_field(avoid_topic),
                }

            questions = st.session_state.get("edit_questions")
            if questions is not None:
                with st.expander("設問・解法を編集"):
                    questions_raw = st.text_area("設問JSON", json.dumps(questions, ensure_ascii=False, indent=2),
                                                 height=300, key=f"edit_items_{selected_edit_id}")
            if st.button("変更を保存", key=f"save_edit_{selected_edit_id}"):
                try:
                    exam_payload: Dict[str, Any] = {"why_this_text": "", "likely_question_types": []}
                    if exam_intent.get("why_this_text") or exam_intent.get("likely_question_types"):
                        exam_payload = exam_intent

                    reuse_payload: Dict[str, Any] = {}
                    avoid_next = reuse_notes.get("avoid_next_time", {}) or {}
                    if avoid_next.get("grammar") or avoid_next.get("topic"):
                        reuse_payload = reuse_notes

                    payload = {
                        "meta": meta,
                        "text": text,
                        "structure": {"paragraph_roles": roles, "logic_relations": rels},
                        "grammar_analysis": grammar_items,
                        "vocab_analysis": {"keywords": keywords, "collocations": collocations},
                        "related_sources": [],
                        "exam_intent": exam_payload,
                        "reuse_notes": reuse_payload,
                    }
                    if questions is not None:
                        payload["questions"] = strict_json_loads(questions_raw)
                    passage_id, _ = insert_or_update_unified_json(
                        payload, int(selected_edit_id), replace_if_exists=True
                    )
                    refresh_db_views()
                    st.session_state["save_notice"] = f"変更を保存しました。passage_id = {passage_id}"
                    st.rerun()
                except Exception as exc:
                    st.error(f"保存に失敗しました: {exc}")

            st.divider()
            st.caption("削除は取り消せません。")
            confirm_delete = st.checkbox("削除を確認する", value=False)
            if st.button("削除する"):
                if not confirm_delete:
                    st.warning("削除するには確認にチェックしてください。")
                else:
                    try:
                        delete_passage(int(selected_edit_id))
                        refresh_db_views()
                        st.session_state["save_notice"] = "削除しました。"
                        st.rerun()
                    except Exception as exc:
                        st.error(f"削除に失敗しました: {exc}")

    with tab_grammar:
        st.subheader("文法タグ一致の抜粋")
        all_tags = load_all_tag_codes(db_path)
        selected_tags = st.multiselect("文法タグ", all_tags)
        keyword_grammar = st.text_input("キーワード/フレーズ")
        search_button = st.button("検索")

        if search_button:
            results = search_grammar_snippets(
                tag_codes=[t.upper() for t in selected_tags],
                level_tag=level_sel,
                source_exam=exam_sel,
                year=year_sel,
                text_type=type_sel,
                keyword=keyword_grammar,
            )
            st.write(f"該当 {len(results)} 件")
            if not results:
                st.info("該当する抜粋がありません。")
            else:
                for i, item in enumerate(results, start=1):
                    st.markdown(f"{i}. {item['span_en']}")
                    st.write(f"タグ: {', '.join(item['tag_codes']) if item['tag_codes'] else 'なし'}")
                    meta_line = (
                        f"{item['source_exam']} ({item['year']}) | "
                        f"{item['level_tag']} | {item['text_type']} | テーマ: {item['topic']}"
                    )
                    st.caption(meta_line)
                    if item["explanation_jp"]:
                        st.write(item["explanation_jp"])
                    if item["difficulty"]:
                        st.write(f"難易度: {item['difficulty']}")
                    st.divider()

    with tab_vocab:
        st.subheader("キーワード/コロケーション一覧")
        st.caption("学校名の絞り込みは source_exam の部分一致です。")

        with st.form("vocab_list_form"):
            school_query = st.text_input("学校名（部分一致）", "", key="vocab_school_query")
            level_choice = st.selectbox(
                "レベルタグ",
                [ALL_OPTION] + sorted(df["level_tag"].dropna().unique().tolist()),
                key="vocab_level_choice",
            )
            year_choice = st.selectbox(
                "年度",
                [ALL_OPTION] + sorted(df["year"].dropna().unique().tolist(), reverse=True),
                key="vocab_year_choice",
            )
            word_query = st.text_input(
                "単語/表現/注記", "", key="vocab_word_query"
            )
            submitted = st.form_submit_button("検索")

        if submitted:
            st.session_state["vocab_kw"] = load_keyword_items(
                db_path=db_path,
                school_query=school_query,
                level_tag=level_choice,
                year_value=year_choice,
                word_query=word_query,
            )
            st.session_state["vocab_coll"] = load_collocation_items(
                db_path=db_path,
                school_query=school_query,
                level_tag=level_choice,
                year_value=year_choice,
                expr_query=word_query,
            )

        kw_df = st.session_state.get("vocab_kw")
        coll_df = st.session_state.get("vocab_coll")
        if kw_df is None or coll_df is None:
            st.info("条件を設定して「検索」を押すと結果が表示されます。")
        else:
            tab_kw, tab_coll = st.tabs(["キーワード", "コロケーション"])
            with tab_kw:
                st.write(f"キーワード {len(kw_df)} 件")
                if kw_df.empty:
                    st.info("該当するキーワードがありません。")
                else:
                    st.dataframe(kw_df, width="stretch", height=500)
            with tab_coll:
                st.write(f"コロケーション {len(coll_df)} 件")
                if coll_df.empty:
                    st.info("該当するコロケーションがありません。")
                else:
                    st.dataframe(coll_df, width="stretch", height=500)

    with tab_export:
        st.subheader("JSONL書き出し")
        st.caption("条件に合うデータを JSONL として生成し、ダウンロードします。")

        years = sorted(df["year"].dropna().unique().tolist())
        year_options = [NONE_OPTION] + [str(y) for y in years]

        if "export_download_name" not in st.session_state:
            st.session_state["export_download_name"] = "english_kb_export.jsonl"
        if "export_download_data" not in st.session_state:
            st.session_state["export_download_data"] = None
        if "export_download_count" not in st.session_state:
            st.session_state["export_download_count"] = 0

        with st.form("export_jsonl_form"):
            download_name = st.text_input(
                "ダウンロードファイル名",
                key="export_download_name",
            )
            school_names = st.text_input(
                "学校名（カンマ区切り）",
                "",
                key="export_school_names",
            )
            level_tags = st.multiselect(
                "レベルタグ",
                sorted(df["level_tag"].dropna().unique().tolist()),
                key="export_level_tags",
            )
            year_min = st.selectbox("開始年", year_options, key="export_year_min")
            year_max = st.selectbox("終了年", year_options, key="export_year_max")
            legacy_export = st.checkbox("旧拡張項目も出力（固定スキーマの対象外）", value=False)
            submitted = st.form_submit_button("JSONLを生成")

        if submitted:
            st.session_state["export_download_data"] = None
            st.session_state["export_download_count"] = 0
            try:
                min_year_val = coerce_int(year_min) if year_min != NONE_OPTION else None
                max_year_val = coerce_int(year_max) if year_max != NONE_OPTION else None
                if (
                    min_year_val is not None
                    and max_year_val is not None
                    and min_year_val > max_year_val
                ):
                    st.error("開始年は終了年以下にしてください。")
                else:
                    school_filters = parse_filter_list(school_names)
                    with st.spinner("JSONLを生成中..."):
                        count, download_data = build_jsonl_filtered(
                            db_path=db_path,
                            school_filters=school_filters,
                            level_tags=level_tags,
                            year_min=min_year_val,
                            year_max=max_year_val,
                            include_legacy=legacy_export,
                        )
                    st.session_state["export_download_data"] = download_data
                    st.session_state["export_download_count"] = count
            except Exception as exc:
                st.error(f"JSONL生成に失敗しました: {exc}")

        export_download_data = st.session_state.get("export_download_data")
        if export_download_data is not None:
            export_count = st.session_state.get("export_download_count", 0)
            st.success(f"JSONLを生成しました（{export_count}件）")
            st.download_button(
                "JSONLをダウンロード",
                data=export_download_data,
                file_name=normalize_download_filename(download_name),
                mime="application/x-ndjson",
                key="export_jsonl_download",
            )


if __name__ == "__main__":
    main()
