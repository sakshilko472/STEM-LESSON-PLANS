"""
STEM Lesson Plans - backend API

Endpoints:
  GET  /index                     -> subjects-by-grade map + local topic-example index (fast local fallback)
  POST /subjects-search           -> live web search for a grade's current subject list (NCERT.nic.in / epathshala)  [access-key gated]
  POST /chapters-search           -> live web search for a book's current chapter list (NCERT.nic.in / epathshala)   [access-key gated]
  POST /generate-lesson-plan      -> generates a full lesson plan JSON for a given selection                         [access-key gated]

Run locally:
  pip install -r requirements.txt
  cp .env.example .env   # then fill in ANTHROPIC_API_KEY
  uvicorn main:app --reload

The API key never leaves this server - the frontend only ever talks to these
endpoints over its own network, so nothing secret is shipped to the browser.

Optional: set APP_ACCESS_KEY in the environment to require a matching
`X-App-Key` header on the three endpoints that call the Anthropic API (and
therefore cost money per call). Leave it unset for local development - the
check is skipped entirely when no key is configured. Set it once you deploy
this somewhere public, so a random visitor with the URL can't run up your bill.
"""

import hmac
import json
import os
from pathlib import Path
from typing import List, Literal, Optional

from anthropic import Anthropic
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv()

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
if not ANTHROPIC_API_KEY:
    raise RuntimeError("ANTHROPIC_API_KEY is not set. Copy .env.example to .env and fill it in.")

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5")
APP_ACCESS_KEY = os.environ.get("APP_ACCESS_KEY")  # optional - see module docstring

client = Anthropic(api_key=ANTHROPIC_API_KEY)

DATA_PATH = Path(__file__).parent / "data" / "index_data.json"

app = FastAPI(title="STEM Lesson Plans API")

# Allow the frontend (file://, localhost, or your deployed domain) to call this API.
# Tighten allow_origins to your actual frontend domain once deployed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_access_key(x_app_key: Optional[str] = Header(default=None)):
    """No-op if APP_ACCESS_KEY isn't set (local dev). Once it is set - e.g. on a
    public deployment - every request to a gated endpoint must include a matching
    X-App-Key header, or it's rejected before any Anthropic API call is made."""
    if APP_ACCESS_KEY and not (x_app_key and hmac.compare_digest(x_app_key, APP_ACCESS_KEY)):
        raise HTTPException(status_code=401, detail="Missing or incorrect access key.")


# ---------- Index data (grades, subjects, local topic examples) ----------

def load_index_data() -> dict:
    if not DATA_PATH.exists():
        return {"subjects_by_grade": {}, "topics": []}
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/index")
def get_index():
    """Returns subjects_by_grade (grades 1-12) and the local topics example index,
    so the frontend can build the Grade / Subject / Chapter / Topic dropdowns."""
    return load_index_data()


# ---------- Live subject search (NCERT.nic.in / epathshala) ----------

class SubjectSearchRequest(BaseModel):
    grade: str
    medium: str = "english"          # english | hindi | urdu | regional | other
    book_title: Optional[str] = ""   # used when medium == "other"


SUBJECT_SEARCH_SYSTEM = """You are a research assistant with web search access. Search ncert.nic.in and epathshala.gov.in to find the CURRENT full list of subjects NCERT publishes textbooks for at the given grade and medium, as per the latest syllabus on the site. Output ONLY valid JSON (no markdown fences, no commentary) as an array of subject name strings, e.g. ["Hindi", "English", "Mathematics", "Science"]. List every subject NCERT currently publishes a book for at this grade, in the order typically presented on the site. If you cannot confirm the exact current list, return your best matching NCERT subject list for that grade and append one extra string at the end: "Could not confirm exact current list - showing closest NCERT match"."""

MEDIUM_LABELS = {
    "english": "English medium",
    "hindi": "Hindi medium",
    "urdu": "Urdu medium",
    "regional": "regional-language translation",
}


@app.post("/subjects-search", dependencies=[Depends(require_access_key)])
def subjects_search(req: SubjectSearchRequest):
    medium_label = req.book_title.strip() if req.medium == "other" and req.book_title else MEDIUM_LABELS.get(req.medium, "English medium")
    user_prompt = f"Grade: {req.grade}\nMedium: {medium_label}\nFind the current NCERT subject list for this grade and return the JSON array now."

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=1000,
            system=SUBJECT_SEARCH_SYSTEM,
            messages=[{"role": "user", "content": user_prompt}],
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Anthropic API error: {e}")

    raw_text = "".join(block.text for block in response.content if block.type == "text")
    raw_text = raw_text.replace("```json", "").replace("```", "").strip()

    try:
        subjects = json.loads(raw_text)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="Could not parse subject list. Try again.")

    return {"subjects": subjects}


# ---------- Live chapter search (NCERT.nic.in / epathshala) ----------

class ChapterSearchRequest(BaseModel):
    grade: str
    subject: str
    medium: str = "english"          # english | hindi | urdu | regional | other
    book_title: Optional[str] = ""   # used when medium == "other"


CHAPTER_SEARCH_SYSTEM = """You are a research assistant with web search access. Search ncert.nic.in and epathshala.gov.in (and DIKSHA if needed) to find the CURRENT NCERT textbook's chapter list for the given grade, subject, and medium/book. Output ONLY valid JSON (no markdown fences, no commentary) as an array of objects: [{"chapterNumber": "1", "chapterName": "..."}]. Include every chapter in the book, in order. If you cannot find the exact book, return your best matching NCERT chapter list and add a final element {"chapterNumber": "note", "chapterName": "Could not confirm exact edition - showing closest NCERT match"}."""


@app.post("/chapters-search", dependencies=[Depends(require_access_key)])
def chapters_search(req: ChapterSearchRequest):
    medium_label = req.book_title.strip() if req.medium == "other" and req.book_title else MEDIUM_LABELS.get(req.medium, "English medium")
    user_prompt = f"Grade: {req.grade}\nSubject: {req.subject}\nBook/medium: {medium_label}\nFind the current chapter list and return the JSON array now."

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=2000,
            system=CHAPTER_SEARCH_SYSTEM,
            messages=[{"role": "user", "content": user_prompt}],
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Anthropic API error: {e}")

    raw_text = "".join(block.text for block in response.content if block.type == "text")
    raw_text = raw_text.replace("```json", "").replace("```", "").strip()

    try:
        chapters = json.loads(raw_text)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="Could not parse chapter list. Try again.")

    return {"chapters": chapters}


# ---------- Lesson plan generation ----------

class Attachment(BaseModel):
    name: str
    media_type: str
    kind: Literal["image", "pdf", "other"]
    base64: Optional[str] = None


class LessonPlanRequest(BaseModel):
    subject: str
    grade: str
    medium: str = "english"
    book_title: Optional[str] = ""
    chapter: str
    topic: str
    index_code: Optional[str] = ""
    page_no: Optional[str] = ""
    prev_topic: Optional[str] = ""
    next_topic: Optional[str] = ""
    video_source: str = "diksha"     # diksha | youtube | khan | none | custom
    custom_video_link: Optional[str] = ""
    batch: str = "Learners"          # Tenderfeet | Learners | Advancers | Aspirers
    difficulty: str = "Standard"     # Easy | Moderate | Standard | Non-school going
    values: List[str] = Field(default_factory=list)   # Team Work, Values, Gender Equality, Empathy
    sections: List[str] = Field(default_factory=list)  # structure section ids to include
    image_mode: str = "none"         # none | ai | upload
    additional_context: Optional[str] = ""
    attachments: List[Attachment] = Field(default_factory=list)


DIFFICULTY_DESCRIPTIONS = {
    "Easy": "Children grasp the concept in one go. The plan can move at a normal pace with a single pass through each idea.",
    "Moderate": "Most children keep pace, but a few may struggle. The plan builds in a bit of extra scaffolding and repetition so everyone reaches an optimum level of understanding.",
    "Standard": "For children already in school who learn at a steady pace. Content stays close to the book/resources, in careful, very simple language, with no shortcuts taken.",
    "Non-school going": "The simplest possible framing - written so an educator can teach it to a child with zero prior exposure to the concept, starting from scratch.",
}

ALL_SECTION_IDS = ["revision", "objective", "sel", "materials", "intro", "activity", "explanation", "practice", "homework"]

LESSON_PLAN_SYSTEM_TEMPLATE = """You are an expert early-grade curriculum designer creating educator-facing lesson plans for Indian classrooms, following a fixed, precise template used by the organization. You have web search available - use it to find the actual NCERT textbook content for the given subject, grade, chapter, and topic before writing the plan. Prioritize official sources in this order: (1) NCERT's own e-textbooks (ncert.nic.in / epathshala), (2) DIKSHA (diksha.gov.in), which hosts NCERT-aligned content QR-linked to the same textbook pages, (3) other established Indian curriculum-aligned sources only if the above don't cover the topic. Do not rely on generic knowledge of the topic if you have not grounded it in a search - the plan must reflect what is actually in the NCERT chapter, not a generic version of the concept.

Output ONLY valid JSON, no markdown fences, no preamble, no commentary.

The JSON schema must be exactly:
{{
  "revision": "string - bridges FROM the previous topic INTO today's topic with a short concrete example, and closes with one sentence previewing how today's topic leads into the next topic given",
  "objective": "string - one clear learning objective",
  "materials": "string - comma separated list of materials required",
  "intro_questions": ["array of 2-4 short questions to open the lesson"],
  "activity_instructions": ["array of short instructor setup instructions"],
  "activity_steps": ["array of strings, each one numbered step like 'Step 1: ...' describing what the educator does, fully scripted and concrete, grounded in the actual chapter content provided"],
  "activity_note": "string - a short educator note plus a 1-2 sentence activity briefing recapping what was learned",
  "explanation_instructions": ["array of short instructor setup instructions for the explanation phase"],
  "explanation_points": ["array of strings - the actual concept explanation with concrete examples drawn from the content provided"],
  "practice_instructions": ["array of short instructor setup instructions for the practice exercise"],
  "practice_worked_example": "string - one fully worked example question and answer",
  "practice_questions": ["array of practice question strings"],
  "practice_answers": ["array of answer strings, same order and count as practice_questions"],
  "homework": "string - one homework task tied to the lesson",
  "sel_competency": "string - exactly one of: Self-Awareness, Self-Management, Social Awareness, Relationship Skills, Responsible Decision-Making (CASEL framework)",
  "sel_integration": "string - 1-2 sentences on how this competency is woven naturally into the activity or explanation already described above, not a separate add-on task",
  "values_integration": "string - if soft skills/values were requested, 1-2 sentences on how EACH requested value/skill is woven into the activity or explanation already written (point to a specific step); empty string if none were requested",
  "image_ideas": ["array of short strings, each 'Caption — search query', suggesting 2-4 images that would help explain this topic; empty array if not requested"],
  "source_note": "string - one line naming which source(s) you actually found and used (e.g. 'NCERT Maths Class 3, Chapter 1, pages 3-4' or 'Could not locate exact NCERT page - grounded in NCERT Class 3 Maths syllabus description instead')"
}}

Only fully populate the fields belonging to these requested sections: {sections_list}. For any field belonging to a section NOT in that list, still include the key but set it to an empty string or empty array. Always populate sel_competency/sel_integration only if "sel" is in the requested sections; always populate values_integration only if soft skills were requested below; always populate image_ideas only if image suggestions were requested below.

Follow these exact rules per segment - do not blur one segment's job into another:

REVISION: Must name the previous topic explicitly and give ONE concrete worked example bridging it to today, AND close by naming the next topic and how today sets it up. If no previous topic is given, briefly ground in the prerequisite knowledge implied by the content instead - do not invent a fake previous topic. If no next topic is given, close with a one-line forward-looking remark instead.

OBJECTIVE: Exactly ONE sentence, starting with "To develop/understand/identify/build..." - never a list, never multiple objectives.

MATERIALS: Concrete, physically real classroom items only (pencils, TV, chart paper, blocks). Never abstract things like "curiosity" or "attention".

INTRO_QUESTIONS: 2-4 short questions that activate prior knowledge or curiosity. These are warm-up questions, NOT the core question the lesson will answer - keep them answerable in seconds.

ACTIVITY: Must be genuinely executable in a real classroom. activity_instructions = short setup lines (display steps, give time to read, etc). activity_steps = numbered "Step 1:", "Step 2:", "Step 3:" format, must specify concrete grouping mechanics (how students are divided) and concrete board/TV work, grounded in the actual chapter content. activity_note = a one-line educator reminder (e.g. "involve every child") PLUS a 1-2 sentence recap of what the activity demonstrated, using a real number/example from the activity.

EXPLANATION: explanation_instructions = short instructor setup lines (show on TV, ask children to note key points). explanation_points = the actual concept taught, using concrete examples drawn directly from the content provided - never generic textbook theory disconnected from the chapter.

PRACTICE EXERCISE: Must include all three, in order: (1) practice_worked_example - one fully solved example modeling the method, (2) practice_questions - a list of independent questions of the same type, (3) practice_answers - correct answers in the same order, same count as practice_questions. Never leave practice_answers empty or placeholder.

HOMEWORK: Exactly ONE task, tied to the student's home/family life, that mirrors the exact skill practiced in class (include a worked example of the homework itself, like "example: Neha Tiwari has 10 letters").

SEL (Social-Emotional Learning): Choose exactly ONE CASEL competency that is genuinely present in the activity you already designed - do not force-fit one that isn't there. sel_integration must point to a specific moment in the Activity or Explanation already written - never a generic statement like "this builds teamwork."

DIFFICULTY LEVEL - "{difficulty}": {difficulty_desc} Write every segment's language to match this level precisely.

BATCH: This plan is for the "{batch}" batch - keep this framing in mind for tone and pacing, though it does not need to be named explicitly in the output.

GENERAL: Ground every segment in the actual NCERT content given - do not invent unrelated content. Match NCERT/educator-manual tone: plain, concrete, classroom-practical, written as direct instructions to the educator."""


def build_video_ref(video_source: str, subject: str, grade: str, topic: str, custom_link: str) -> str:
    import urllib.parse
    q = urllib.parse.quote(f"{subject} class {grade} {topic} NCERT".strip())
    if video_source == "youtube":
        return f"YouTube search: https://www.youtube.com/results?search_query={q}"
    if video_source == "khan":
        return f"Khan Academy search: https://www.khanacademy.org/search?search_again=1&page_search_query={urllib.parse.quote(topic)}"
    if video_source == "diksha":
        return f'Search DIKSHA (diksha.gov.in) for: "{topic}" under {subject}, Grade {grade}'
    if video_source == "custom":
        return custom_link or "-"
    return "-"


@app.post("/generate-lesson-plan", dependencies=[Depends(require_access_key)])
def generate_lesson_plan(req: LessonPlanRequest):
    sections = [s for s in req.sections if s in ALL_SECTION_IDS] or ALL_SECTION_IDS
    difficulty_desc = DIFFICULTY_DESCRIPTIONS.get(req.difficulty, DIFFICULTY_DESCRIPTIONS["Standard"])
    medium_label = req.book_title.strip() if req.medium == "other" and req.book_title else MEDIUM_LABELS.get(req.medium, "English medium")
    video_ref = build_video_ref(req.video_source, req.subject, req.grade, req.topic, req.custom_video_link)

    system_prompt = LESSON_PLAN_SYSTEM_TEMPLATE.format(
        sections_list=", ".join(sections),
        difficulty=req.difficulty,
        difficulty_desc=difficulty_desc,
        batch=req.batch,
    )

    context_block = ""
    if req.additional_context:
        context_block = (
            "Additional context/notes from the educator (use alongside your search, not instead of it):\n"
            f'"""\n{req.additional_context}\n"""\n'
        )

    attachment_note = ""
    content_blocks = []
    for att in req.attachments:
        if att.kind == "image" and att.base64:
            content_blocks.append({"type": "image", "source": {"type": "base64", "media_type": att.media_type, "data": att.base64}})
        elif att.kind == "pdf" and att.base64:
            content_blocks.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": att.base64}})
        else:
            attachment_note += f"\n(Attached but not parsed: {att.name})"

    user_prompt = f"""Subject: {req.subject}
Grade: {req.grade or 'not specified'}
Book/medium: {medium_label}
Chapter name: {req.chapter}
Topic for this lesson: {req.topic}
NCERT page reference (if known): {req.page_no or 'not specified'}
Index code (serial no. in chapter): {req.index_code or 'not specified'}
Batch: {req.batch}
Difficulty/understanding level: {req.difficulty}
Soft skills/values to weave in: {', '.join(req.values) if req.values else 'none requested'}
Image suggestions requested: {'yes' if req.image_mode == 'ai' else 'no'}
Previous topic (for revision continuity): {req.prev_topic or 'none given - use general prerequisite knowledge'}
Next topic (for forward-looking revision): {req.next_topic or 'none given'}
Requested sections: {', '.join(sections)}

{context_block}{attachment_note}
Search for the actual NCERT content for this chapter and topic before generating. Then generate the lesson plan JSON now."""

    user_content = [{"type": "text", "text": user_prompt}, *content_blocks]

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=8000,
            system=system_prompt,
            messages=[{"role": "user", "content": user_content}],
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Anthropic API error: {e}")

    raw_text = "".join(block.text for block in response.content if block.type == "text")
    raw_text = raw_text.replace("```json", "").replace("```", "").strip()

    try:
        plan = json.loads(raw_text)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="Could not parse generated plan as JSON. Try again.")

    plan["_meta"] = {
        "subject": req.subject,
        "grade": req.grade,
        "medium_label": medium_label,
        "chapter": req.chapter,
        "topic": req.topic,
        "index_code": req.index_code,
        "page_no": req.page_no,
        "video": video_ref,
        "batch": req.batch,
        "difficulty": req.difficulty,
        "values": req.values,
        "sections": sections,
        "image_mode": req.image_mode,
    }
    return plan


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL}
