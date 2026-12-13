"""Read structured exam questions in the passage browser and the image review."""
import streamlit as st

from validation import split_paragraphs

FORMATS = {
    "single_choice": "単一選択", "multiple_choice": "複数選択", "true_false": "正誤判定",
    "ordering": "整序", "fill_blank": "空所補充", "insertion": "文挿入",
    "short_answer": "短答", "translation": "翻訳", "summary": "要約",
    "writing": "英作文", "other": "その他", "unknown": "形式不明",
}
STATUSES = {"official": "公式解答", "proposed": "AI解答例", "unresolved": "未確定"}


def question_label(question):
    number = question["number"] or question["id"]
    return f"{number} ｜ {FORMATS[question['format']]} ｜ {STATUSES[question['answer']['status']]}"


def show_question(question, passage, *, reveal=True):
    pages = "・".join(map(str, question["pages"]))
    st.caption(f"設問ID {question['id']}　画像 {pages} ページ")
    st.text(question["prompt"])
    if question["constraints"]:
        st.markdown("**解答条件**")
        st.text("　／　".join(question["constraints"]))
    for choice in question["choices"]:
        st.text(f"{choice['id']}　{choice['text']}")
    if not reveal:
        return
    answer = question["answer"]
    st.divider()
    st.markdown(f"**{STATUSES[answer['status']]}**")
    if answer["status"] != "unresolved":
        separator = " → " if question["format"] == "ordering" else "、"
        if answer["choice_ids"]:
            st.text(separator.join(answer["choice_ids"]))
        if answer["text"]:
            st.text(answer["text"])
    if answer["source"]:
        st.text("出典・根拠　" + answer["source"])
    for note in question["review_notes"]:
        st.warning(note)
    if question["evidence"]:
        st.markdown("**本文の根拠**")
        paragraphs = split_paragraphs(passage)
        for evidence in question["evidence"]:
            number = evidence["paragraph"]
            with st.container(border=True):
                st.caption(f"第{number}段落")
                st.text(evidence["quote"])
                if 1 <= number <= len(paragraphs):
                    with st.expander("段落全体を読む"):
                        st.text(paragraphs[number - 1])
    if question["solution_steps"]:
        st.markdown("**解答までの手順**")
        for index, step in enumerate(question["solution_steps"], 1):
            st.text(f"{index}. {step}")
    if question["choice_explanations"]:
        st.markdown("**選択肢別の解説**")
        for item in question["choice_explanations"]:
            st.text(f"{item['choice_id']}　{item['explanation']}")


def browse_questions(passage):
    metadata = passage["meta_json"]
    questions = metadata.get("questions") if isinstance(metadata, dict) else None
    if not questions:
        st.info("この本文には設問が登録されていません。")
        return
    labels = [f"{i + 1} / {len(questions)}　{question_label(q)}" for i, q in enumerate(questions)]
    selected = st.selectbox("設問を選択", labels, key=f"browse_question_{passage['id']}")
    reveal = st.toggle("解答・解説を表示", value=True, key="browse_show_answers")
    show_question(questions[labels.index(selected)], passage["passage_en"], reveal=reveal)
    if reveal:
        with st.expander("設問JSONを確認"):
            st.json(questions)
