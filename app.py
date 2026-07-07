"""
ExamForge (Mock-Mind) - AI Mock Test Generator - Flask Backend
----------------------------------------------------------------
Handles:
  1. Sign up / log in / log out via Supabase Auth
  2. Document upload & text extraction (PDF / DOCX / TXT)
  3. RAG pipeline: chunk the document, embed the chunks with the Gemini
     embedding API, retrieve only the passages relevant to the requested
     difficulty/format, and hand *those* to Gemini for question generation
     (instead of blindly truncating the first ~20k characters).
  4. Persisting tests & results in Supabase, scoped to the logged-in user
  5. Auto-scoring submitted answers

Environment variables required (put these in a .env file, see .env.example):
  GEMINI_API_KEY          - Your Google AI Studio / Gemini API key
  GEMINI_MODEL            - Chat/generation model (default: gemini-2.0-flash)
  GEMINI_EMBEDDING_MODEL  - Embedding model for RAG (default: text-embedding-004)
  SUPABASE_URL            - Your Supabase project URL
  SUPABASE_KEY            - Your Supabase service_role key (server-side only)
"""

import os
import re
import json
import uuid
import functools
import html
import html.parser
import traceback
from collections import OrderedDict

from flask import Flask, request, jsonify, render_template, g
from flask_cors import CORS
from dotenv import load_dotenv
import requests

import PyPDF2
import docx

try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy ships in requirements.txt
    np = None

# Supabase client (optional - app still runs without it, just won't persist
# or authenticate users; every auth-gated route reports that clearly).
try:
    from supabase import create_client, Client
    from supabase.lib.client_options import ClientOptions
except ImportError:
    create_client = None
    Client = None
    ClientOptions = None

load_dotenv()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
GEMINI_EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "text-embedding-004")

GEMINI_GENERATE_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
)
GEMINI_EMBED_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_EMBEDDING_MODEL}:batchEmbedContents?key={GEMINI_API_KEY}"
)

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")

def _initialize_supabase_client(url: str, key: str):
    """Create a Supabase client without the incompatible custom options object."""
    if not create_client or not url or not key:
        return None

    try:
        # The custom ClientOptions object is not compatible with the current
        # supabase package layout in this environment, so prefer the default
        # client initialization path for a server-side Flask app.
        return create_client(url, key)
    except AttributeError:
        traceback.print_exc()
        try:
            return create_client(url, key)
        except Exception:
            traceback.print_exc()
            return None
    except Exception:
        traceback.print_exc()
        return None


supabase: "Client | None" = _initialize_supabase_client(SUPABASE_URL, SUPABASE_KEY)  # type: ignore

app = Flask(__name__)
CORS(app)
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024  # 15 MB upload limit

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt"}

# ---------------------------------------------------------------------------
# In-memory RAG document store
# ---------------------------------------------------------------------------
# Keyed by document_id -> { user_id, filename, chunks, embeddings, char_count }
# This is process-local (fine for a single dev/prototype server). For a
# multi-worker production deployment, swap this for a persistent vector
# store (e.g. Supabase/Postgres with the pgvector extension).
_MAX_DOCS_IN_MEMORY = 200
DOCUMENT_STORE: "OrderedDict[str, dict]" = OrderedDict()


def _store_document(doc: dict) -> str:
    doc_id = str(uuid.uuid4())
    DOCUMENT_STORE[doc_id] = doc
    DOCUMENT_STORE.move_to_end(doc_id)
    while len(DOCUMENT_STORE) > _MAX_DOCS_IN_MEMORY:
        DOCUMENT_STORE.popitem(last=False)
    return doc_id


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def get_bearer_token() -> "str | None":
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header.split(" ", 1)[1].strip()
    return None


def get_current_user():
    """Validates the request's bearer token against Supabase Auth.
    Returns the Supabase user object, or None if missing/invalid."""
    if not supabase:
        return None
    token = get_bearer_token()
    if not token:
        return None
    try:
        resp = supabase.auth.get_user(token)
        return resp.user if resp else None
    except Exception:
        return None


def require_auth(fn):
    """Route decorator: rejects the request with 401 unless a valid
    Supabase session token is present. Stashes the user on flask.g.user
    and the raw token on flask.g.token for use inside the route."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not supabase:
            return jsonify({"error": "Authentication is not configured on the server."}), 500

        user = get_current_user()
        if not user:
            return jsonify({"error": "Please log in to continue."}), 401

        g.user = user
        g.token = get_bearer_token()
        return fn(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Helpers: text extraction
# ---------------------------------------------------------------------------
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def extract_text_from_pdf(file_stream) -> str:
    reader = PyPDF2.PdfReader(file_stream)
    text = []
    for page in reader.pages:
        content = page.extract_text()
        if content:
            text.append(content)
    return "\n".join(text)


def extract_text_from_docx(file_stream) -> str:
    document = docx.Document(file_stream)
    return "\n".join(p.text for p in document.paragraphs if p.text.strip())


def extract_text_from_txt(file_stream) -> str:
    raw = file_stream.read()
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="ignore")
    return raw


def extract_text(file_storage) -> str:
    filename = file_storage.filename
    ext = filename.rsplit(".", 1)[1].lower()

    if ext == "pdf":
        return extract_text_from_pdf(file_storage.stream)
    elif ext == "docx":
        return extract_text_from_docx(file_storage.stream)
    elif ext == "txt":
        return extract_text_from_txt(file_storage.stream)
    else:
        raise ValueError("Unsupported file type")


class _HTMLTextExtractor(html.parser.HTMLParser):
    """Extracts visible text from an HTML document while ignoring scripts/styles."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        self._block_tags = {
            "p",
            "div",
            "section",
            "article",
            "li",
            "ul",
            "ol",
            "table",
            "tr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "br",
        }

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if tag in self._block_tags and self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if tag in self._block_tags and self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth > 0:
            return
        text = data.strip()
        if not text:
            return
        if self.parts and not self.parts[-1].endswith((" ", "\n")):
            self.parts.append(" ")
        self.parts.append(text)

    def get_text(self) -> str:
        text = "".join(self.parts)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
        return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def extract_text_from_html(html_text: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.get_text()


# ---------------------------------------------------------------------------
# RAG: chunking, embedding, retrieval
# ---------------------------------------------------------------------------
def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list:
    """Splits text into overlapping chunks along paragraph boundaries where
    possible, falling back to hard slicing for very long paragraphs."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text]

    chunks = []
    current = ""
    for para in paragraphs:
        candidate = f"{current}\n\n{para}".strip() if current else para
        if len(candidate) <= chunk_size:
            current = candidate
            continue

        if current:
            chunks.append(current)
        if len(para) <= chunk_size:
            current = para
        else:
            # Hard-slice an overly long paragraph into chunk-sized pieces
            for i in range(0, len(para), chunk_size - overlap):
                chunks.append(para[i:i + chunk_size])
            current = ""

    if current:
        chunks.append(current)

    # Stitch a small overlap between consecutive chunks for retrieval context
    if overlap > 0 and len(chunks) > 1:
        overlapped = [chunks[0]]
        for i in range(1, len(chunks)):
            tail = chunks[i - 1][-overlap:]
            overlapped.append(f"{tail} {chunks[i]}".strip())
        chunks = overlapped

    return chunks


def embed_texts(texts: list) -> "list | None":
    """Calls Gemini's batchEmbedContents endpoint. Returns a list of
    embedding vectors (list of floats), or None if embedding isn't
    available (missing key, network error, etc.) so callers can gracefully
    fall back to non-RAG behaviour instead of failing the whole request."""
    if not GEMINI_API_KEY or not texts:
        return None
    try:
        requests_payload = [
            {
                "model": f"models/{GEMINI_EMBEDDING_MODEL}",
                "content": {"parts": [{"text": t}]},
            }
            for t in texts
        ]
        resp = requests.post(
            GEMINI_EMBED_URL, json={"requests": requests_payload}, timeout=90
        )
        resp.raise_for_status()
        data = resp.json()
        return [e["values"] for e in data["embeddings"]]
    except Exception:
        traceback.print_exc()
        return None


def cosine_similarity(a: list, b: list) -> float:
    if np is not None:
        a_arr, b_arr = np.array(a), np.array(b)
        denom = (np.linalg.norm(a_arr) * np.linalg.norm(b_arr)) or 1e-10
        return float(np.dot(a_arr, b_arr) / denom)
    # Pure-python fallback if numpy isn't installed
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    return dot / ((norm_a * norm_b) or 1e-10)


def retrieve_relevant_chunks(doc: dict, query: str, top_k: int = 8) -> str:
    """Core of the RAG pipeline: embeds the query, ranks the document's
    pre-embedded chunks by cosine similarity, and returns the concatenated
    top-k passages. Falls back to a plain truncation of the full text if
    embeddings aren't available for the document or the query."""
    chunks = doc.get("chunks") or []
    embeddings = doc.get("embeddings")

    if not embeddings or not chunks:
        return (doc.get("full_text") or "")[:20000]

    query_embedding = embed_texts([query])
    if not query_embedding:
        return (doc.get("full_text") or "")[:20000]

    query_vec = query_embedding[0]
    scored = [
        (cosine_similarity(query_vec, chunk_vec), idx)
        for idx, chunk_vec in enumerate(embeddings)
    ]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_indices = sorted(idx for _, idx in scored[:top_k])  # restore reading order
    selected = [chunks[i] for i in top_indices]
    return "\n\n---\n\n".join(selected)


def retrieval_query_for(level: str, exam_type: str) -> str:
    """Builds the natural-language query used to retrieve the passages most
    useful for the requested difficulty and question format."""
    focus = {
        "beginner": "core definitions, key facts, and basic concepts explicitly stated",
        "intermediate": "concepts that connect to each other and require applying understanding",
        "advanced": "nuanced arguments, edge cases, and ideas that require analysis or inference",
    }.get(level, "the most important concepts")

    format_focus = {
        "mcq": "including plausible distractors and specific facts to distinguish options",
        "short_answer": "including explanatory passages suitable for open-ended answers",
        "fill_blank": "including precise, quotable facts, terms, and figures",
    }.get(exam_type, "")

    return f"Passages covering {focus}, {format_focus} for building exam questions."


# ---------------------------------------------------------------------------
# Helpers: Gemini prompt construction & call
# ---------------------------------------------------------------------------
LEVEL_GUIDANCE = {
    "beginner": (
        "Use simple, direct language. Focus on definitions, basic facts, and core "
        "concepts explicitly stated in the text. Avoid multi-step reasoning."
    ),
    "intermediate": (
        "Test understanding and application of concepts. Include questions that "
        "require connecting two or more ideas from the text, not just recall."
    ),
    "advanced": (
        "Test deep analysis, inference, and synthesis. Include questions that "
        "require critical thinking, comparing concepts, or applying ideas to new "
        "scenarios implied (not explicitly stated) by the text."
    ),
}

EXAM_TYPE_SCHEMA = {
    "mcq": (
        "Return each question as an object with EXACTLY these keys: "
        '"question" (string), "options" (array of exactly 4 strings), '
        '"correct_answer" (string, must exactly match one of the options), '
        '"explanation" (string, 1-2 sentences).'
    ),
    "short_answer": (
        "Return each question as an object with EXACTLY these keys: "
        '"question" (string), "sample_answer" (string, an ideal model answer, '
        "2-4 sentences), \"key_points\" (array of 2-4 short strings covering what "
        "a good answer should mention)."
    ),
    "fill_blank": (
        "Return each question as an object with EXACTLY these keys: "
        '"question" (string, a sentence with a blank shown as "_____"), '
        '"answer" (string, the exact word/phrase that fills the blank), '
        '"hint" (string, a short optional hint).'
    ),
}


def build_prompt(source_text: str, level: str, exam_type: str, num_questions: int) -> str:
    level_note = LEVEL_GUIDANCE.get(level, LEVEL_GUIDANCE["intermediate"])
    schema_note = EXAM_TYPE_SCHEMA.get(exam_type, EXAM_TYPE_SCHEMA["mcq"])

    # Guard against extremely long retrieved context blowing up the prompt
    trimmed_text = source_text[:20000]

    prompt = f"""You are an expert exam-setter creating a mock test from study material.

SOURCE MATERIAL (retrieved passages most relevant to this test):
\"\"\"
{trimmed_text}
\"\"\"

TASK:
Generate exactly {num_questions} {exam_type.replace('_', ' ')} questions based ONLY on
the source material above.

DIFFICULTY LEVEL: {level}
{level_note}

OUTPUT FORMAT:
{schema_note}

Respond with ONLY valid JSON (no markdown fences, no commentary) in this exact shape:
{{"questions": [ ... ]}}
"""
    return prompt


CHAT_MODE_INSTRUCTIONS = {
    "default": (
        "Answer the user's question helpfully and concisely, like a friendly, "
        "knowledgeable study assistant."
    ),
    "explain": (
        "Explain the concept the user is asking about clearly and simply, as if "
        "teaching someone encountering it for the first time. Use a short example "
        "if it helps."
    ),
    "summarize": (
        "Summarize the relevant material concisely, in a few short, clear points."
    ),
    "quiz_me": (
        "Instead of just answering, quiz the user: ask them one or two short "
        "questions about the topic to test their understanding, then invite them "
        "to answer."
    ),
}


def call_gemini_chat(prompt: str) -> str:
    """Same Gemini generateContent endpoint as call_gemini(), but returns
    plain conversational text instead of forcing/parsing structured JSON."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured on the server.")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.6},
    }

    resp = requests.post(GEMINI_GENERATE_URL, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()

    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError) as exc:
        raise RuntimeError(f"Unexpected Gemini response shape: {data}") from exc


def call_gemini(prompt: str) -> dict:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured on the server.")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            "responseMimeType": "application/json",
        },
    }

    resp = requests.post(GEMINI_GENERATE_URL, json=payload, timeout=90)
    resp.raise_for_status()
    data = resp.json()

    try:
        text_out = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError) as exc:
        raise RuntimeError(f"Unexpected Gemini response shape: {data}") from exc

    # Strip accidental markdown code fences just in case
    cleaned = re.sub(r"^```(json)?|```$", "", text_out.strip(), flags=re.MULTILINE).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Could not parse JSON from Gemini output: {cleaned[:500]}") from exc

    if "questions" not in parsed or not isinstance(parsed["questions"], list):
        raise RuntimeError("Gemini output missing 'questions' array.")

    return parsed


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def health():
    return jsonify({
        "status": "ok",
        "gemini_configured": bool(GEMINI_API_KEY),
        "supabase_configured": bool(supabase),
    })


def serialize_session(session, user) -> dict:
    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "expires_at": session.expires_at,
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": (user.user_metadata or {}).get("full_name", ""),
        },
    }


@app.route("/api/auth/signup", methods=["POST"])
def signup():
    if not supabase:
        return jsonify({"error": "Authentication is not configured on the server."}), 500

    body = request.get_json(force=True, silent=True) or {}
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    full_name = (body.get("full_name") or "").strip()

    if not email or "@" not in email:
        return jsonify({"error": "Please enter a valid email address."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if not full_name:
        return jsonify({"error": "Please enter your name."}), 400

    # Use the admin API (service_role key) to create users. This bypasses
    # Supabase's client-side email rate limits and auto-confirms the email
    # so users can sign in immediately without inbox verification.
    try:
        supabase.auth.admin.create_user({
            "email": email,
            "password": password,
            "email_confirm": True,
            "user_metadata": {"full_name": full_name},
        })
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": _friendly_auth_error(exc)}), 400

    # Now sign them in to get a session token
    try:
        result = supabase.auth.sign_in_with_password({
            "email": email, "password": password,
        })
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": "Account created but login failed. Please try logging in manually."}), 500

    if not result.session:
        return jsonify({"error": "Account created but login failed. Please try logging in manually."}), 500

    return jsonify(serialize_session(result.session, result.user))


@app.route("/api/auth/login", methods=["POST"])
def login():
    if not supabase:
        return jsonify({"error": "Authentication is not configured on the server."}), 500

    body = request.get_json(force=True, silent=True) or {}
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Please enter your email and password."}), 400

    try:
        result = supabase.auth.sign_in_with_password({"email": email, "password": password})
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": _friendly_auth_error(exc)}), 401

    if not result.session:
        return jsonify({"error": "Login failed. Please check your credentials."}), 401

    return jsonify(serialize_session(result.session, result.user))


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    token = get_bearer_token()
    if supabase and token:
        try:
            supabase.auth.sign_out(token)
        except Exception:
            pass  # Client discards its token regardless of server-side result
    return jsonify({"status": "ok"})


@app.route("/api/auth/me", methods=["GET"])
def me():
    user = get_current_user()
    if not user:
        return jsonify({"error": "Not authenticated."}), 401
    return jsonify({
        "id": user.id,
        "email": user.email,
        "full_name": (user.user_metadata or {}).get("full_name", ""),
    })


def _friendly_auth_error(exc: Exception) -> str:
    candidates = []
    for attr in ("message", "details", "error", "error_description", "body"):
        value = getattr(exc, attr, None)
        if value:
            candidates.append(str(value))

    if getattr(exc, "args", None):
        candidates.extend(str(arg) for arg in exc.args if arg)

    if str(exc):
        candidates.append(str(exc))

    msg = " ".join(candidates).lower()

    if any(phrase in msg for phrase in ("already registered", "already exists", "duplicate", "user already")):
        return "An account with that email already exists. Try logging in instead."
    if any(phrase in msg for phrase in ("invalid login credentials", "invalid password", "incorrect email or password", "wrong password", "invalid_grant")):
        return "Incorrect email or password."
    if any(phrase in msg for phrase in ("email not confirmed", "confirm your email", "email confirmation", "confirmation required")):
        return "Please confirm your email before logging in."
    if any(phrase in msg for phrase in ("rate limit", "too many requests", "too many emails", "email rate limit")):
        return "Too many login/signup attempts. Please wait a few minutes and try again, or use a different email address if needed."
    if any(phrase in msg for phrase in ("signup disabled", "signups not allowed", "signups disabled")):
        return "Signup is currently disabled for this project."
    return "Something went wrong. Please try again."


@app.route("/api/upload", methods=["POST"])
@require_auth
def upload():
    """Accepts a file upload, extracts its text, chunks it, and embeds the
    chunks (RAG indexing) so /api/generate can retrieve only the passages
    relevant to the requested test instead of guessing from a truncation."""
    if "file" not in request.files:
        return jsonify({"error": "No file part in the request."}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected."}), 400

    if not allowed_file(file.filename):
        return jsonify({"error": "Unsupported file type. Use PDF, DOCX, or TXT."}), 400

    try:
        text = extract_text(file)
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": f"Failed to extract text: {exc}"}), 500

    if not text or len(text.strip()) < 50:
        return jsonify({"error": "Could not extract enough readable text from this file."}), 400

    chunks = chunk_text(text)
    embeddings = embed_texts(chunks)  # None if embedding isn't available; RAG falls back gracefully

    doc_id = _store_document({
        "user_id": g.user.id,
        "filename": file.filename,
        "full_text": text,
        "chunks": chunks,
        "embeddings": embeddings,
    })

    return jsonify({
        "document_id": doc_id,
        "filename": file.filename,
        "char_count": len(text),
        "chunk_count": len(chunks),
        "rag_enabled": bool(embeddings),
    })


@app.route("/api/ingest/link", methods=["POST"])
@require_auth
def ingest_link():
    """Fetches a URL, extracts readable text, indexes it for RAG, and returns
    the same shape used by file uploads so the frontend can use it immediately."""
    body = request.get_json(force=True, silent=True) or {}
    url = (body.get("url") or "").strip()

    if not url:
        return jsonify({"error": "Please provide a URL."}), 400

    try:
        response = requests.get(
            url,
            timeout=20,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        return jsonify({"error": f"Could not fetch that URL: {exc}"}), 400

    content_type = (response.headers.get("content-type") or "").lower()
    if "text/html" in content_type or "application/xhtml+xml" in content_type:
        text = extract_text_from_html(response.text)
    else:
        text = response.text

    text = (text or "").strip()
    if len(text) < 50:
        return jsonify({"error": "Could not extract enough readable text from that URL."}), 400

    try:
        chunks = chunk_text(text)
        embeddings = embed_texts(chunks)
        doc_id = _store_document({
            "user_id": g.user.id,
            "filename": url,
            "full_text": text,
            "chunks": chunks,
            "embeddings": embeddings,
        })
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": f"Failed to ingest link: {exc}"}), 500

    return jsonify({
        "document_id": doc_id,
        "filename": url,
        "char_count": len(text),
        "chunk_count": len(chunks),
        "rag_enabled": bool(embeddings),
    })


@app.route("/api/ingest/text", methods=["POST"])
@require_auth
def ingest_text():
    """Accepts pasted text, indexes it for RAG, and returns the same shape
    used by file uploads so the frontend can start generating tests."""
    body = request.get_json(force=True, silent=True) or {}
    text = (body.get("text") or "").strip()

    if not text:
        return jsonify({"error": "Please provide some text to ingest."}), 400
    if len(text) < 50:
        return jsonify({"error": "Please provide at least a few sentences of text."}), 400

    try:
        chunks = chunk_text(text)
        embeddings = embed_texts(chunks)
        doc_id = _store_document({
            "user_id": g.user.id,
            "filename": "Pasted text",
            "full_text": text,
            "chunks": chunks,
            "embeddings": embeddings,
        })
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": f"Failed to ingest text: {exc}"}), 500

    return jsonify({
        "document_id": doc_id,
        "filename": "Pasted text",
        "char_count": len(text),
        "chunk_count": len(chunks),
        "rag_enabled": bool(embeddings),
    })


@app.route("/api/chat", methods=["POST"])
@require_auth
def chat():
    """Powers the "Ask AI assistant..." bar. If a document_id from an
    active upload/link/text ingestion is passed, the reply is grounded in
    the most relevant retrieved passages (reusing the same RAG helper as
    /api/generate); otherwise it answers from general knowledge."""
    body = request.get_json(force=True, silent=True) or {}
    message = (body.get("message") or "").strip()
    mode = (body.get("mode") or "default").lower()
    document_id = body.get("document_id")

    if not message:
        return jsonify({"error": "Please enter a message."}), 400
    if mode not in CHAT_MODE_INSTRUCTIONS:
        mode = "default"

    context_block = ""
    doc = DOCUMENT_STORE.get(document_id) if document_id else None
    if doc and doc.get("user_id") == g.user.id:
        source_text = retrieve_relevant_chunks(doc, message, top_k=5)
        if source_text.strip():
            context_block = (
                "\n\nRELEVANT STUDY MATERIAL (draw on this if it's relevant to "
                f'the question):\n"""\n{source_text[:8000]}\n"""\n'
            )

    prompt = f"""You are MockMind-AI's study assistant, built into a mock-test app.
{CHAT_MODE_INSTRUCTIONS[mode]}
{context_block}
USER MESSAGE:
{message}

Reply in plain conversational text (no markdown headers or bullet-heavy
formatting unless it genuinely helps), and keep it focused rather than long."""

    try:
        reply = call_gemini_chat(prompt)
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": str(exc)}), 502

    # Best-effort chat history logging. Non-fatal: the `chat_messages` table
    # is created by supabase_migrations_v2.sql - until you run that, these
    # inserts just fail silently and the chat still works fine either way.
    try:
        supabase.table("chat_messages").insert([
            {"user_id": g.user.id, "role": "user", "mode": mode, "message": message},
            {"user_id": g.user.id, "role": "assistant", "mode": mode, "message": reply},
        ]).execute()
    except Exception:
        pass

    return jsonify({"reply": reply})


@app.route("/api/generate", methods=["POST"])
@require_auth
def generate():
    """Retrieves the passages relevant to the requested test (RAG) from the
    uploaded, pre-embedded document, generates questions from them via
    Gemini, saves the test, and returns it."""
    body = request.get_json(force=True, silent=True) or {}

    document_id = body.get("document_id")
    level = (body.get("level") or "intermediate").lower()
    exam_type = (body.get("exam_type") or "mcq").lower()
    title = (body.get("title") or "Untitled Test").strip()
    try:
        num_questions = int(body.get("num_questions", 5))
    except (TypeError, ValueError):
        num_questions = 5
    num_questions = max(1, min(num_questions, 20))

    if level not in LEVEL_GUIDANCE:
        return jsonify({"error": "Invalid level."}), 400
    if exam_type not in EXAM_TYPE_SCHEMA:
        return jsonify({"error": "Invalid exam type."}), 400

    doc = DOCUMENT_STORE.get(document_id)
    if not doc or doc["user_id"] != g.user.id:
        return jsonify({"error": "Please upload a document first (or re-upload - it may have expired)."}), 400

    query = retrieval_query_for(level, exam_type)
    source_text = retrieve_relevant_chunks(doc, query)

    if len(source_text.strip()) < 50:
        return jsonify({"error": "Please provide more source text (upload a document first)."}), 400

    prompt = build_prompt(source_text, level, exam_type, num_questions)

    try:
        result = call_gemini(prompt)
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": str(exc)}), 502

    questions = result["questions"]
    test_id = str(uuid.uuid4())

    test_record = {
        "id": test_id,
        "title": title,
        "level": level,
        "exam_type": exam_type,
        "questions": questions,
    }

    try:
        supabase.table("tests").insert({**test_record, "user_id": g.user.id}).execute()
    except Exception:
        traceback.print_exc()  # Non-fatal: still return the generated test

    return jsonify(test_record)


@app.route("/api/submit", methods=["POST"])
@require_auth
def submit():
    """Scores a submitted set of answers against a test's questions."""
    body = request.get_json(force=True, silent=True) or {}
    test_id = body.get("test_id")
    questions = body.get("questions")  # frontend sends questions back to avoid a DB round trip
    answers = body.get("answers", {})  # {"0": "Paris", "1": "B", ...}
    exam_type = (body.get("exam_type") or "mcq").lower()

    if not questions:
        return jsonify({"error": "No questions provided to score."}), 400

    graded = []
    correct_count = 0
    auto_gradable = exam_type in ("mcq", "fill_blank")

    for idx, q in enumerate(questions):
        user_answer = str(answers.get(str(idx), "")).strip()
        item = {"question": q.get("question"), "user_answer": user_answer}

        if exam_type == "mcq":
            correct = q.get("correct_answer", "").strip()
            is_correct = user_answer.strip().lower() == correct.lower()
            item.update({"correct_answer": correct, "is_correct": is_correct,
                         "explanation": q.get("explanation", "")})
            if is_correct:
                correct_count += 1

        elif exam_type == "fill_blank":
            correct = q.get("answer", "").strip()
            is_correct = user_answer.strip().lower() == correct.lower()
            item.update({"correct_answer": correct, "is_correct": is_correct})
            if is_correct:
                correct_count += 1

        else:  # short_answer -> self-review, no auto grading
            item.update({
                "sample_answer": q.get("sample_answer", ""),
                "key_points": q.get("key_points", []),
            })

        graded.append(item)

    score_payload = {
        "test_id": test_id,
        "exam_type": exam_type,
        "total": len(questions),
        "auto_gradable": auto_gradable,
        "correct": correct_count if auto_gradable else None,
        "results": graded,
    }

    try:
        supabase.table("results").insert({
            "id": str(uuid.uuid4()),
            "test_id": test_id,
            "user_id": g.user.id,
            "score": correct_count if auto_gradable else None,
            "total": len(questions),
            "answers": answers,
        }).execute()
    except Exception:
        traceback.print_exc()

    return jsonify(score_payload)


@app.route("/api/tests", methods=["GET"])
@require_auth
def list_tests():
    """Returns the current user's previously generated tests."""
    try:
        resp = supabase.table("tests").select(
            "id, title, level, exam_type, created_at"
        ).eq("user_id", g.user.id).order("created_at", desc=True).limit(20).execute()
        return jsonify({"tests": resp.data})
    except Exception as exc:
        traceback.print_exc()
        return jsonify({"error": str(exc)}), 500


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    # use_reloader=False avoids a second process re-initializing the Supabase
    # client and in-memory document store outside the main thread.
    app.run(debug=True, use_reloader=False, host="0.0.0.0", port=port)