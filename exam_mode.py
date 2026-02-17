import streamlit as st
import tempfile
import os
import time
import pandas as pd
from PyPDF2 import PdfReader
from openai import OpenAI

from score import evaluate_image_answer  
from quit_dialog import render_quit_dialog

import docx
from pptx import Presentation
from pdf2image import convert_from_bytes


# ---------- CONFIG ----------
LLM_API_KEY = os.getenv("OPENROUTER_API_KEY")
MODEL_NAME = "openai/gpt-4o-mini"

client = OpenAI(
    api_key=LLM_API_KEY,
    base_url="https://openrouter.ai/api/v1"
)

# ==========================================================
# TEXT EXTRACTION (OCR FULLY FIXED)
# ==========================================================

def extract_text_from_file(uploaded_file):

    text = ""
    file_type = uploaded_file.name.split('.')[-1].lower()

    uploaded_file.seek(0)

    # ---------------- PDF ----------------
    if file_type == "pdf":

        try:
            reader = PdfReader(uploaded_file)
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    text += extracted + "\n"
        except:
            text = ""

        # OCR fallback
        if not text.strip():
            uploaded_file.seek(0)
            images = convert_from_bytes(uploaded_file.read())

            for img in images:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                    img.save(tmp.name)
                    tmp_path = tmp.name

                result = evaluate_image_answer(tmp_path)
                extracted_text = result.get("cleaned_answer", "")

                if extracted_text.strip():
                    text += extracted_text + "\n"

                os.remove(tmp_path)

    # ---------------- DOCX ----------------
    elif file_type in ["docx", "doc"]:

        document = docx.Document(uploaded_file)

        for para in document.paragraphs:
            text += para.text + "\n"

        for rel in document.part._rels.values():
            if "image" in rel.target_ref:

                img_data = rel.target_part.blob

                with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                    tmp.write(img_data)
                    tmp_path = tmp.name

                result = evaluate_image_answer(tmp_path)
                extracted_text = result.get("cleaned_answer", "")

                if extracted_text.strip():
                    text += extracted_text + "\n"

                os.remove(tmp_path)

    # ---------------- PPTX ----------------
    elif file_type in ["pptx", "ppt"]:

        prs = Presentation(uploaded_file)

        for slide in prs.slides:
            for shape in slide.shapes:

                if hasattr(shape, "text") and shape.text:
                    text += shape.text + "\n"

                if shape.shape_type == 13:

                    img_data = shape.image.blob

                    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                        tmp.write(img_data)
                        tmp_path = tmp.name

                    result = evaluate_image_answer(tmp_path)
                    extracted_text = result.get("cleaned_answer", "")

                    if extracted_text.strip():
                        text += extracted_text + "\n"

                    os.remove(tmp_path)

    return text


def extract_questions_from_files(uploaded_files, num_questions):

    combined_text = ""

    for file in uploaded_files:
        combined_text += extract_text_from_file(file) + "\n\n"

    if not combined_text.strip():
        st.error("No readable text found.")
        return []

    prompt = f"""
Extract exactly {num_questions} exam questions.

Format:
1. Question
2. Question
3. Question

Text:
{combined_text}
"""

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2
    )

    raw = response.choices[0].message.content.split("\n")

    questions = [
        q.strip()
        for q in raw
        if q.strip() and q.strip()[0].isdigit()
    ]

    return questions[:num_questions]


def evaluate_answer_improved(question, answer):

    prompt = f"""
Evaluate strictly.

Question:
{question}

Answer:
{answer}

Format:
Score: X/10
Feedback: ...
Improvements: ...
"""

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2
    )

    return response.choices[0].message.content


# ==========================================================
# MAIN APP
# ==========================================================

def run_exam_mode():

    st.set_page_config(page_title="Proctor AI", layout="wide")

    if "exam_active" not in st.session_state:
        st.session_state.exam_active = False
        st.session_state.current_q_idx = 0
        st.session_state.results = []
        st.session_state.questions = []
        st.session_state.submitted = False
        st.session_state.start_time = None
        st.session_state.eval_mode = "Text"
        st.session_state.time_limit = 2
        st.session_state.last_submitted_q = -1

    st.title("📝 Proctor Exam Mode")

    # ================= SETUP =================
    if not st.session_state.exam_active:

        eval_mode = st.radio("Evaluation Type", ["Text", "Image (Handwritten)"])
        num_q = st.number_input("Number of Questions", 1, 20, 1)
        time_limit = st.number_input("Minutes per Question", 1, 30, 2)

        uploaded_files = st.file_uploader(
            "Upload Files",
            type=["pdf", "docx", "doc", "pptx", "ppt"],
            accept_multiple_files=True
        )

        if st.button("🚀 Start Examination"):

            if not uploaded_files:
                st.error("Upload at least one file.")
                return

            qs = extract_questions_from_files(uploaded_files, num_q)

            if qs:
                st.session_state.questions = qs
                st.session_state.exam_active = True
                st.session_state.eval_mode = eval_mode
                st.session_state.time_limit = time_limit
                st.session_state.start_time = time.time()
                st.rerun()

        return

    # ================= EXAM =================

    q_idx = st.session_state.current_q_idx
    total_qs = len(st.session_state.questions)

    if q_idx >= total_qs:

        st.header("🏆 Final Report")

        df = pd.DataFrame(st.session_state.results)
        st.table(df[["Q#", "Score", "Question"]])

        for res in st.session_state.results:
            with st.expander(res["Question"]):
                st.write(res["Feedback"])

        if st.button("Start New Exam"):
            st.session_state.clear()
            st.rerun()

        return

    curr_q = st.session_state.questions[q_idx]
    elapsed = time.time() - st.session_state.start_time
    rem_sec = max(0, int((st.session_state.time_limit * 60) - elapsed))

    st.sidebar.metric("Time Remaining", f"{rem_sec}s")
    st.sidebar.progress(q_idx / total_qs)

    if render_quit_dialog():
        st.session_state.exam_active = False
        st.rerun()

    st.subheader(f"Question {q_idx + 1}")
    st.info(curr_q)

    # ================= ANSWER INPUT =================

    if st.session_state.eval_mode == "Image (Handwritten)":

        img_file = st.file_uploader(
            "Upload Answer Image",
            type=["jpg", "png", "jpeg"],
            key=f"up_{q_idx}"
        )

        img_key = f"img_q_{q_idx}"

        if img_key not in st.session_state:
            st.session_state[img_key] = ""

        if img_file and st.button("OCR Extract"):

            img_file.seek(0)

            with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                tmp.write(img_file.read())
                tmp_path = tmp.name

            result = evaluate_image_answer(tmp_path)
            st.session_state[img_key] = result.get("cleaned_answer", "")

            os.remove(tmp_path)

        user_ans = st.text_area(
            "Review Extracted Text",
            key=img_key,
            height=200,
            disabled=rem_sec == 0 or st.session_state.submitted
        )

    else:

        user_ans = st.text_area(
            "Type your answer:",
            key=f"text_q_{q_idx}",
            height=200,
            disabled=rem_sec == 0 or st.session_state.submitted
        )

    # ================= SUBMIT =================

    if not st.session_state.submitted:

     if st.button("Submit Answer"):

        if not user_ans or not user_ans.strip():

            evaluation = """Score: 0/10
Feedback: No answer was provided.
Improvements: Attempt the question and include relevant concepts."""

            score = "Score: 0/10"

        else:
            with st.spinner("Grading..."):
                evaluation = evaluate_answer_improved(curr_q, user_ans)

            score_line = [
                line for line in evaluation.split("\n")
                if "Score:" in line
            ]

            score = score_line[0] if score_line else "N/A"

        st.session_state.results.append({
            "Q#": q_idx + 1,
            "Question": curr_q[:60] + "...",
            "Score": score,
            "Feedback": evaluation
        })

        st.session_state.submitted = True
        st.session_state.last_submitted_q = q_idx
        st.rerun()


    # ================= NEXT =================

    if st.session_state.submitted:


        if st.button("Next Question ➡️"):
            st.session_state.current_q_idx += 1
            st.session_state.submitted = False
            st.session_state.start_time = time.time()

            if f"text_q_{q_idx}" in st.session_state:
                del st.session_state[f"text_q_{q_idx}"]

            if f"img_q_{q_idx}" in st.session_state:
                del st.session_state[f"img_q_{q_idx}"]

            st.rerun()

    if rem_sec > 0 and not st.session_state.submitted:
        time.sleep(1)
        st.rerun()


if __name__ == "__main__":
    run_exam_mode()
