"""Streamlit screens for analysis and original-exercise preparation."""

from hashlib import sha256
import sqlite3
import json

from codex_progress import CodexJob
from codex_workflow import DOCUMENTS, parse_material, run_codex
from exam_pdf import markdown_pdf
from image_analysis import image_screen

import streamlit as st

from validate_grading import validate as validate_grading
from validate_grading import validate_companion
from validation import BASE, read_json
from workflows import (
    DIMENSIONS, MODES, analysis_package, analysis_request, check_analysis, model_json,
    prepare_generation, read_corpora, search_records, search_terms, suggested_target,
)

MAX_CORPUS_BYTES = 10 * 1024 * 1024


def show_errors(errors):
    st.error("\n\n".join(errors[:20]))
    if len(errors) > 20:
        st.caption(f"ほか {len(errors) - 20} 件")


def analysis_screen(db_path, save):
    image_screen(db_path, save)
    st.subheader('英文を入力して解析')
    st.caption("Codex CLIで解析するか、依頼ZIPを外部AIに渡せます。実行時は入力英文がCodexに送信されます。")
    passage = st.text_area("確認済みの英文", height=170, key="ai_passage")
    a, b, c = st.columns([3, 1, 2])
    source = a.text_input("出典・大問", key="ai_source")
    year = b.text_input("年度", max_chars=4, key="ai_year")
    levels = read_json(BASE / "schema/schema.json")["json_schema"]["schema"]
    levels = levels["properties"]["meta"]["properties"]["level_tag"]["enum"]
    level = c.selectbox("レベル", levels, key="ai_level")
    tags = "RGL"
    st.caption("文法タグは RGL（RG_LITE_V1）で出力します。")
    request = None
    if passage.strip():
        try:
            request = analysis_request(passage, source.strip(), year.strip(), level, tags)
            st.download_button("解析依頼ZIP", analysis_package(request), "uesi-analysis-request.zip",
                               mime="application/zip", key="ai_analysis_zip")
        except ValueError as exc:
            st.error(str(exc))
    if st.button("Codexで英文を解析", disabled=request is None, type="primary"):
        try:
            job = CodexJob(run_codex, analysis_package(request))
            st.session_state["ai_returned_analysis"] = job.display("Codex 英文解析")
        except (OSError, ValueError) as exc:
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


def generation_screen(db_path, sources, export_selected, levels):
    st.caption("検索条件を指定すると、一致した本文が作問対象になります。条件が空の場合は出典から選べます。")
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
        levels = sorted({row["meta"]["level_tag"] for row, _ in upload_records[0]
                         if isinstance(row["meta"].get("level_tag"), str) and row["meta"]["level_tag"]})
    source_key = sha256(f"{input_kind}\0{db_path}".encode()).hexdigest()
    query = st.text_input("AND検索", placeholder="例　立命館大学　2025　環境　RGL3-4",
                          help="空白または AND で区切った全語を、同じ本文の解析データから部分一致で検索します。",
                          key="gen_query")
    selected_levels = st.multiselect("作問用レベルタグ", levels, key="gen_levels_" + source_key,
                                     help="複数選択するといずれかに一致する本文を使います。")
    if not sources:
        st.button("Codexで作問", disabled=True)
        st.info("出典が記録された解析データを追加してください。")
        return
    terms = search_terms(query)
    if query.strip() and not terms:
        st.info("AND の前後に検索語を入力してください。")
        return
    searching = bool(terms or selected_levels)
    if searching:
        try:
            if upload_records is None:
                content = export_selected(sources, selected_levels)
                upload_records = read_corpora([("selected-db.jsonl", content)])
            matches = search_records(upload_records[0], terms, selected_levels)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.error(str(exc))
            return
        st.write(f"検索結果　{len(matches)} 件")
        if not matches:
            st.info("一致する本文がありません。検索語またはレベルタグを変更してください。")
            return
        rows = []
        for index, (row, _) in enumerate(matches, 1):
            meta = row["meta"]
            rows.append({"番号": index, "出典・大問": meta["source_exam"],
                         "年度": str(meta.get("year") or ""), "レベル": str(meta.get("level_tag") or ""),
                         "テーマ": str(meta.get("topic") or ""), "本文冒頭": row["text"]["passage"][:70]})
        st.dataframe(rows, hide_index=True)
        if st.checkbox("検索結果から個別に選択", key="gen_pick"):
            choice_key = sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
            chosen = st.multiselect("採用する本文番号", range(1, len(rows) + 1), key="gen_rows_" + choice_key)
            if not chosen:
                return
            matches = [matches[number - 1] for number in chosen]
        records = matches
        reports = upload_records[1]
        selected = sorted({location["source_exam"] for _, location in records})
        categories = {row["meta"]["level_tag"] in ("[HS]", "[HS-ADV]") for row, _ in records
                      if row["meta"].get("level_tag")}
        if len(categories) > 1:
            st.warning("高校入試と大学入試が含まれています。レベルタグか本文番号で一方に絞ってください。")
            return
    else:
        selected = st.multiselect("採用する出典・大問", sources, key=f"gen_sources_{source_key}")
        if not selected:
            st.button("Codexで作問", disabled=True)
            return
    source_targets = {}
    with st.expander("出典ごとの対象名を確認・変更", expanded=not searching):
        for source in selected:
            source_id = sha256(source.encode()).hexdigest()
            source_targets[source] = st.text_input(
                f"対象名 — {source}", value=suggested_target(source) if searching else "",
                key=f"gen_target_{searching}_{source_key}_{source_id}",
                help="同じ大学・試験の複数出典には、同じ正式名称を指定してください。",
            ).strip()
    a, b = st.columns(2)
    if searching and categories:
        high_school = True in categories
        a.caption("高校入試" if high_school else "大学入試")
    else:
        high_school = a.selectbox("入試区分", ["大学入試", "高校入試"], key="gen_exam_kind") == "高校入試"
    multiple = len(set(source_targets.values())) > 1
    default_mode = int(searching and multiple and not high_school)
    mode = b.selectbox("生成モード", list(MODES)[:1] if high_school else list(MODES),
                       index=default_mode, format_func=MODES.get, key=f"gen_mode_{default_mode}")
    if high_school and multiple:
        st.info("同じ高校入試の資料は「出典ごとの対象名を確認・変更」で対象名を揃えてください。")
        return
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
        st.button("Codexで作問", disabled=True)
        return
    with st.expander("生成用パッケージ", expanded=True):
        try:
            if not searching:
                if upload_records is None:
                    upload_records = read_corpora([("selected-db.jsonl", export_selected(selected, []))])
                records, reports = upload_records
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


        st.caption("実行すると採用した解析データと依頼条件をCodexに送信します。")
        if st.button("Codexで作問"):
            try:
                raw = CodexJob(run_codex, package).display("Codex 作問")
                st.session_state["exam_result"] = (raw, material_only)
            except (OSError, ValueError) as exc:
                st.error(str(exc))


def manuscript_screen():
    result = st.session_state.get("exam_result")
    documents = {"manual": "自由原稿"}
    data = {}
    if result:
        raw, material_only = result
        st.download_button("直近の作問結果を保存", raw, "result.json")
        try:
            data = parse_material(raw, material_only)
            documents.update({"material": "素材英文・和訳"} if material_only else DOCUMENTS)
            if not material_only:
                grading = data.get("grading")
                errors = validate_grading(grading)
                if not errors:
                    for key in ("source_profile", "metadata"):
                        errors.extend(validate_companion(grading, data.get(key), key + ".json"))
                if errors:
                    show_errors(errors)
                else:
                    st.success("採点JSONと関連ファイルの機械検証を通過しました。")
                    for key in ("grading", "metadata", "source_profile"):
                        st.download_button(key + ".json", json.dumps(data[key], ensure_ascii=False, indent=2),
                                           key + ".json", mime="application/json")
        except (ValueError, RecursionError) as exc:
            st.error(str(exc))
    st.caption("各原稿を編集して個別に出力できます。変更後は採点JSONとの対応も確認してください。")
    for key, label in documents.items():
        with st.expander(label, expanded=(key == "problem" or (not data and key == "manual") or key == "material")):
            initial = data.get(key, "") if key != "manual" else ""
            identity = sha256(initial.encode()).hexdigest()
            markdown = st.text_area(label + "（Markdown）", initial, height=300, key=f"md_{key}_{identity}")
            if not markdown.strip():
                continue
            st.download_button("Markdownを保存", markdown, key + ".md", key="download_md_" + key)
            if st.button("PDFを作成", key="build_" + key):
                try:
                    st.session_state["pdf_" + key] = (markdown, markdown_pdf(markdown))
                except (RuntimeError, ValueError) as exc:
                    st.error(str(exc))
            saved = st.session_state.get("pdf_" + key)
            if saved and saved[0] == markdown:
                st.download_button("PDFを保存", saved[1], key + ".pdf", mime="application/pdf",
                                   key="download_pdf_" + key)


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


def render_workflows(db_path, sources, export_selected, save, levels):
    analysis, generation, grading = st.tabs(["英文解析", "予想問題作成", "採点データ検証"])
    with analysis:
        analysis_screen(db_path, save)
    with generation:
        generation_screen(db_path, sources, export_selected, levels)
        st.subheader("原稿編集・PDF出力")
        manuscript_screen()
    with grading:
        grading_screen()
