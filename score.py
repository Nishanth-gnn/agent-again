from typing import TypedDict
import os
import cv2
import requests
import uuid
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, END

# --------------------------------------------------
# ENV
# --------------------------------------------------
load_dotenv()

OCR_API_KEY = "K86032675288957"
OCR_URL = "https://api.ocr.space/parse/image"

llm = ChatOpenAI(
    api_key=os.getenv("OPENROUTER_API_KEY"),
    base_url="https://openrouter.ai/api/v1",
    model="gpt-3.5-turbo"
)

# --------------------------------------------------
# OCR HELPERS
# --------------------------------------------------
def ocr_space(image_path: str) -> str:
    try:
        with open(image_path, "rb") as f:
            res = requests.post(
                OCR_URL,
                files={"file": f},
                data={
                    "apikey": OCR_API_KEY,
                    "language": "eng",
                    "OCREngine": 2,
                    "isOverlayRequired": False
                },
                timeout=30
            )

        data = res.json()

        if "ParsedResults" not in data or not data["ParsedResults"]:
            return ""

        return data["ParsedResults"][0].get("ParsedText", "").strip()

    except Exception:
        return ""

def preprocess(path: str) -> str:
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    img = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    _, img = cv2.threshold(img, 150, 255, cv2.THRESH_BINARY)
    out = f"pre_{uuid.uuid4().hex}.png"
    cv2.imwrite(out, img)
    return out

# --------------------------------------------------
# LANGGRAPH STATE
# --------------------------------------------------
class EvalState(TypedDict):
    image_path: str
    extracted_text: str
    evaluation: str

# --------------------------------------------------
# GRAPH NODES
# --------------------------------------------------
def ocr_node(state: EvalState):
    text = ocr_space(state["image_path"])

    if not text:
        processed = preprocess(state["image_path"])
        text = ocr_space(processed)

    if not text:
        text = "[OCR FAILED – NO TEXT EXTRACTED]"

    return {"extracted_text": text}

def cleanup_node(state: EvalState):
    if "OCR FAILED" in state["extracted_text"]:
        return state

    prompt = f"""
Fix spelling and grammar only.
Preserve technical meaning.
Do NOT add content.

Text:
{state['extracted_text']}
"""
    cleaned = llm.invoke(prompt).content.strip()
    return {"extracted_text": cleaned}

def evaluation_node(state: EvalState):
    prompt = f"""
You are an exam evaluator.

Question:
What is the A* search algorithm?

Student Answer:
{state['extracted_text']}

Return:
Score out of 5
2–3 lines feedback
"""
    evaluation = llm.invoke(prompt).content.strip()
    return {"evaluation": evaluation}

# --------------------------------------------------
# GRAPH BUILD
# --------------------------------------------------
graph = StateGraph(EvalState)
graph.add_node("ocr", ocr_node)
graph.add_node("cleanup", cleanup_node)
graph.add_node("evaluate", evaluation_node)

graph.set_entry_point("ocr")
graph.add_edge("ocr", "cleanup")
graph.add_edge("cleanup", "evaluate")
graph.add_edge("evaluate", END)

app = graph.compile()

# --------------------------------------------------
# ✅ SAFE EXPORT FUNCTION (IMPORTANT FIX)
# --------------------------------------------------
def evaluate_image_answer(image_path: str) -> dict:
    try:
        result = app.invoke({"image_path": image_path})

        if not result:
            raise ValueError("Empty LangGraph result")

        return {
            "cleaned_answer": result.get("extracted_text", "[No text extracted]"),
            "evaluation": result.get("evaluation", "Evaluation failed.")
        }

    except Exception as e:
        # 🔒 GUARANTEED SAFE RETURN
        return {
            "cleaned_answer": "[Image evaluation failed]",
            "evaluation": f"Error during evaluation: {str(e)}"
        }