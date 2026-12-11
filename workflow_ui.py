"""Streamlit screens for analysis and original-exercise preparation."""

from hashlib import sha256
import sqlite3

import streamlit as st

from validate_grading import validate as validate_grading
from validate_grading import validate_companion
from validation import BASE, read_json
from workflows import (
    DIMENSIONS, MODES, analysis_package, analysis_request, check_analysis, model_json,
    prepare_generation, read_corpora,
)

MAX_CORPUS_BYTES = 10 * 1024 * 1024


def show_errors(errors):
    st.error("\n\n".join(errors[:20]))
    if len(errors) > 20:
        st.caption(f"ほか {len(errors) - 20} 件")


def analysis_screen(db_path, save):
    st.caption("原文を確認し、依頼ZIPを利用するAIに渡してください。返却されたJSONをここで検証・登録します。")
    passage = st.text_area("確認済みの英文", height=170, key="ai_passage")
    a, b, c = st.columns([3, 1, 2])
    source = a.text_input("出典・大問", key="ai_source")
    year = b.text_input("年度", max_chars=4, key="ai_year")
    levels = read_json(BASE / "schema/schema.json")["json_schema"]["schema"]
    levels = levels["properties"]["meta"]["properties"]["level_tag"]["enum"]
    level = c.selectbox("レベル", levels, key="ai_level")
    tags = st.selectbox("文法タグ体系", ["RGL", "RG"], key="ai_tags",
                        format_func=lambda value: "RGL（軽量）" if value == "RGL" else "RG（詳細）")
    request = None
    if passage.strip():
        try:
            request = analysis_request(passage, source.strip(), year.strip(), level, tags)
            st.download_button("解析依頼ZIP", analysis_package(request), "uesi-analysis-request.zip",
                               mime="application/zip", key="ai_analysis_zip")
        except ValueError as exc:
            st.error(str(exc))
    returned = st.text_area("返却された解析JSON", height=200, key="ai_returned_analysis")
    payload = None
    if returned.strip() and request:
        try:
            candidate = model_json(returned)
            errors = check_analysis(candidate, request)
        except (ValueError, RecursionError) as exc:
            errors = [str(exc)]
        if errors:
            show_errors(errors)
        else:
            payload = candidate
            st.success("原文・構造・参照の機械検証を通過しました。")
    if payload is None:
        return
    fingerprint = sha256(f"{db_path}\0{returned}".encode("utf-8")).hexdigest()
    confirmed = st.checkbox("登録先と内容を確認し、未監査として登録する", key=f"ai_confirm_{fingerprint}")
    if st.button("検証済みJSONを追加", disabled=not confirmed, key="ai_save"):
        try:
            save(payload)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.error(str(exc))


def generation_screen(db_path, sources, export_selected):
    st.caption("出典を選び、大学・試験ごとの集計と生成指示をまとめてAIに渡せます。")
    input_kind = st.radio("参照資料", ["選択中のDB", "解析JSONLファイル"], horizontal=True, key="gen_kind")
    upload_records = None
    if input_kind == "解析JSONLファイル":
        uploads = st.file_uploader("解析JSONL", type=["jsonl"], accept_multiple_files=True, key="gen_upload")
        if not uploads:
            return
        try:
            if sum(file.size for file in uploads) > MAX_CORPUS_BYTES:
                raise ValueError("アップロードは合計10 MBまでです。対象を絞ってください。")
            if len({file.name for file in uploads}) != len(uploads):
                raise ValueError("JSONLファイル名を重複しないようにしてください。")
            upload_records = read_corpora((file.name, file.getvalue()) for file in uploads)
        except ValueError as exc:
            show_errors(str(exc).splitlines())
            return
        sources = sorted({location["source_exam"] for _, location in upload_records[0]})
    if not sources:
        st.info("出典が記録された解析データを追加してください。")
        return
    source_key = sha256(f"{input_kind}\0{db_path}".encode()).hexdigest()
    selected = st.multiselect("採用する出典・大問", sources, key=f"gen_sources_{source_key}")
    if not selected:
        return
    source_targets = {}
    for source in selected:
        source_id = sha256(source.encode()).hexdigest()
        source_targets[source] = st.text_input(
            f"対象名 — {source}", key=f"gen_target_{source_key}_{source_id}",
            help="同じ大学・試験の複数出典には、同じ正式名称を指定してください。",
        ).strip()
    a, b = st.columns(2)
    high_school = a.selectbox("入試区分", ["大学入試", "高校入試"], key="gen_exam_kind") == "高校入試"
    mode = b.selectbox("生成モード", list(MODES)[:1] if high_school else list(MODES),
                       format_func=MODES.get, key="gen_mode")
    weights = st.text_area("指定する重み（任意）", placeholder="対象名=割合", key="gen_weights",
                           help="1行に1対象を入力します。空欄は均等配分です。") if mode != "single_university" else ""
    dimensions = {}
    if mode == "hybrid":
        targets = list(dict.fromkeys(name for name in source_targets.values() if name))
        with st.expander("次元別の参照先", expanded=True):
            for key, label in DIMENSIONS.items():
                dimensions[key] = st.multiselect(label, targets, key=f"gen_dimension_{key}")
    material_only = st.checkbox("素材英文・和訳・出題意図のみ", key="gen_material_only")
    requirements = st.text_area(
        "追加の指定（任意）", key="gen_requirements",
        placeholder="例　大問3、解答時間15分。確認済みの設問条件があれば出典と一緒に記載。",
    )
    if not all(source_targets.values()):
        return
    with st.expander("生成用パッケージ", expanded=True):
        try:
            if upload_records is not None:
                records, reports = upload_records
            else:
                reports_name = "selected-db.jsonl"
                records, reports = read_corpora([(reports_name, export_selected(selected))])
            profile, package = prepare_generation(
                records, reports, source_targets, mode, weights, dimensions, requirements,
                material_only, high_school,
            )
        except (ValueError, OSError, sqlite3.Error) as exc:
            show_errors(str(exc).splitlines())
            return
        st.write(f"採用 {profile['selected_records']} 件 ／ 除外 {len(profile['excluded_records'])} 件")
        for entry in profile["university_profiles"]:
            words = entry["words"]
            st.text(f"{entry['university']}　{entry['record_count']} 件　"
                    f"実測 {words['min']}–{words['max']} 語（中央値 {words['median']:g}）")
        st.download_button("生成依頼ZIP", package, "uesi-generation-request.zip",
                           mime="application/zip", key="ai_generation_zip")


def grading_screen():
    st.caption("採点JSONのスキーマ、設問・根拠の参照、配点を検証します。")
    with st.form("grading_validation"):
        raw = st.text_area("採点JSON", height=220)
        documents = [
            (filename, st.file_uploader(f"{filename}（任意）", type=["json"], key=f"grading_{filename}"))
            for filename in ("source_profile.json", "metadata.json")
        ]
        submitted = st.form_submit_button("採点データを検証")
    if submitted:
        try:
            grading = model_json(raw)
            errors = validate_grading(grading)
            if not errors:
                for filename, upload in documents:
                    if upload is not None:
                        errors.extend(validate_companion(grading, model_json(upload.getvalue().decode("utf-8-sig")),
                                                         filename))
        except (ValueError, RecursionError) as exc:
            errors = [str(exc)]
        if errors:
            show_errors(errors)
        else:
            st.success(f"採点データの機械検証を通過しました（v{grading['schema_version']}）。")
            st.caption("問題・解説・PDFの一致と、教材としての妥当性は講師が確認します。")


def render_workflows(db_path, sources, export_selected, save):
    analysis, generation, grading = st.tabs(["英文解析", "予想問題作成", "採点データ検証"])
    with analysis:
        analysis_screen(db_path, save)
    with generation:
        generation_screen(db_path, sources, export_selected)
    with grading:
        grading_screen()
