"""Automatic image intake and review in the current Streamlit session."""
from codex_progress import CodexJob
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
import sqlite3

from PIL import Image, ImageOps
import streamlit as st

from codex_workflow import analyze_images
from validation import validate
from workflows import json_text, model_json

MAX_BYTES = 30 * 1024 * 1024


def prepare_pages(files):
    pages = []
    for number, upload in enumerate(files, 1):
        try:
            with Image.open(BytesIO(upload.getvalue()), formats=["JPEG", "PNG", "WEBP"]) as image:
                if image.width * image.height > 25_000_000 or getattr(image, "is_animated", False):
                    raise ValueError
                page = ImageOps.exif_transpose(image)
                page.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
                rgba = page.convert("RGBA")
                flat = Image.new("RGB", rgba.size, "white")
                flat.paste(rgba, mask=rgba.getchannel("A"))
                output = BytesIO()
                flat.save(output, format="PNG")
                pages.append(output.getvalue())
        except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
            raise ValueError(f"{number}枚目を読み取れません。2500万画素以下の静止画を使用してください。") from exc
    return pages


def review_analysis(row, key, save, page_count):
    raw = st.text_area("解析JSON（修正可）", json_text(row), height=220, key="image_json_" + key)
    try:
        candidate = model_json(raw)
        errors = validate(candidate)
        if not errors and "questions" not in candidate:
            errors.append("questions がありません。設問がない画像では [] を指定してください。")
        if not errors and any(page > page_count for q in candidate["questions"] for page in q["pages"]):
            errors.append("設問のページ番号が添付枚数を超えています。")
    except (ValueError, RecursionError) as exc:
        st.error(str(exc))
        return
    if errors:
        st.error("\n".join(errors[:20]))
        return
    for question in candidate["questions"]:
        status = {"official": "公式解答", "proposed": "AI解答例", "unresolved": "未確定"}
        answer = question["answer"]
        with st.expander(f"{question['number']} ｜ {question['format']} ｜ {status[answer['status']]}"):
            st.text(question["prompt"])
            for choice in question["choices"]:
                st.text(f"{choice['id']}　{choice['text']}")
            st.text("解答　" + " ".join(answer["choice_ids"] + [answer["text"]]))
            for item in question["evidence"]:
                st.text(f"第{item['paragraph']}段落　{item['quote']}")
            for step, explanation in enumerate(question["solution_steps"], 1):
                st.text(f"{step}. {explanation}")
            for item in question["choice_explanations"]:
                st.text(f"{item['choice_id']}　{item['explanation']}")
            for note in question["review_notes"]:
                st.warning(note)
    st.download_button("解析JSONを保存", raw, "analysis.json", mime="application/json", key="json_" + key)
    digest = sha256(raw.encode()).hexdigest()
    checked = st.checkbox("画像と英文・出典を照合し、選択中のDBに未監査として登録する",
                          key=f"checked_{key}_{digest}")
    if st.button("画像の解析結果を追加", disabled=not checked, key="insert_" + key):
        try:
            save(candidate)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.error(str(exc))


def image_screen(db_path, save):
    st.subheader("過去問画像から自動解析")
    st.caption("添付すると画像がCodexに送信されます。続きのページは読む順にまとめて選択してください。最大8枚、合計30 MB。")
    uploads = st.file_uploader("過去問の画像", type=["png", "jpg", "jpeg", "webp"],
                               accept_multiple_files=True, key="exam_images")
    state = st.session_state
    if not uploads:
        state.pop("image_job", None)
        return
    if len(uploads) > 8 or sum(item.size for item in uploads) > MAX_BYTES:
        st.error("画像は8枚、合計30 MB以内にしてください。")
        return
    identity = tuple(sha256(item.getvalue()).hexdigest() for item in uploads)
    job = state.get("image_job")
    retry = st.button("画像を再解析", disabled=bool(job and not job[1].future.done()))
    if not job or job[0] != identity or retry:
        try:
            pages = prepare_pages(uploads)
        except ValueError as exc:
            st.error(str(exc))
            return
        job = (identity, CodexJob(analyze_images, pages), uuid4().hex)
        state["image_job"] = job
    with st.expander("添付画像を確認"):
        for number, item in enumerate(uploads, 1):
            st.image(item.getvalue(), caption=f"{number}ページ目")
    try:
        result = job[1].display("Codex 画像解析")
    except (ValueError, OSError, RecursionError) as exc:
        st.error(f"画像解析に失敗しました。{exc}")
        return
    for warning in result["warnings"]:
        st.warning(warning)
    if not result["analyses"]:
        st.warning("解析できる英文がありません。本文全体が鮮明に写った画像で再解析してください。")
    for index, row in enumerate(result["analyses"], 1):
        st.markdown(f"#### 解析結果 {index}")
        content = row.get("text") if isinstance(row, dict) else None
        if isinstance(content, dict):
            st.text(content.get("passage", ""))
            st.text(content.get("jp_translation", ""))
        key = sha256(str((db_path, index, job[2])).encode()).hexdigest()
        review_analysis(row, key, save, len(uploads))
