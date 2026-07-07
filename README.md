# ExamForge — AI Mock Test Generator

Generates mock tests (MCQ / Short Answer / Fill-in-the-Blank) at three
difficulty levels from any PDF, DOCX, or TXT document you upload. The
document is read through a small **RAG (Retrieval-Augmented Generation)**
pipeline — chunked, embedded, and the most relevant passages retrieved for
the requested difficulty/format — before Gemini writes the questions.
Supabase handles authentication and storage. Users sign up / log in before
they can see the upload + generation dashboard, and every test and result
is scoped to their account.

## Stack
- **Frontend:** HTML, CSS, vanilla JS (served by Flask, `templates/` + `static/`)
- **Backend / middleware:** Flask (Python)
- **AI (generation):** Google Gemini API (`generateContent` REST endpoint)
- **AI (retrieval):** Google Gemini embeddings (`batchEmbedContents`), cosine similarity in-process
- **Auth:** Supabase Auth (email + password)
- **Database:** Supabase (Postgres) — stores generated tests & attempt results, scoped per user via `user_id`

## Project structure
```
mock-test-generator/
├── app.py                 # Flask app: upload, generate, submit, tests routes
├── requirements.txt
├── .env.example            # copy to .env and fill in your keys
├── supabase_schema.sql     # run in Supabase SQL editor to create tables
├── templates/
│   └── index.html
└── static/
    ├── style.css
    └── script.js
```

## 1. Setup

```bash
cd mock-test-generator
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and fill in:
- `GEMINI_API_KEY` — from Google AI Studio. Used for both question generation
  (`GEMINI_MODEL`, default `gemini-2.0-flash`) and the RAG retrieval step
  (`GEMINI_EMBEDDING_MODEL`, default `text-embedding-004`).
- `SUPABASE_URL` — from your Supabase project settings (API)
- `SUPABASE_KEY` — the **service_role** key (Project Settings → API → `service_role`,
  not `anon`). This app is backend-driven: the browser never talks to Supabase
  directly, only Flask does, so this key stays server-side and is never sent
  to the browser. Flask uses it both for Auth (signup/login) and to read/write
  `tests`/`results`, always filtering by the authenticated user's id.

## 2. Set up Supabase

1. Create a project at supabase.com.
2. Open **SQL Editor** → paste the contents of `supabase_schema.sql` → run it.
   This creates `tests` and `results` tables (each with a `user_id` column
   referencing `auth.users`) with row-level security policies so a user can
   only read/write their own rows.
3. Open **Authentication → Providers** and confirm **Email** is enabled
   (it is by default).
4. Optional: under **Authentication → Settings**, you can turn **"Confirm
   email"** off for local testing so new accounts can log in immediately
   without clicking a confirmation link. Leave it on for a real deployment.
5. Copy your **Project URL** and **service_role key** into `.env`.

> Auth and data storage both require Supabase — without it configured,
> `/api/auth/*`, `/api/generate`, `/api/submit`, and `/api/tests` will return
> a 500/401 telling you authentication isn't set up.

## 3. Run it

```bash
python app.py
```

Visit **http://localhost:5000**.

## How it works

1. **Sign up / log in** — the app opens on a login/signup screen. Signup
   calls `/api/auth/signup`, which uses `supabase.auth.sign_up()`; login
   calls `/api/auth/login`, which uses `supabase.auth.sign_in_with_password()`.
   The returned Supabase session (access token + user) is stored in the
   browser's `localStorage` and sent as `Authorization: Bearer <token>` on
   every subsequent API call. `/api/auth/me` re-validates the token on page
   load so refreshing the page keeps you logged in; an invalid/expired token
   sends you back to the login screen.
2. **Upload** — user drops a PDF/DOCX/TXT file. Flask extracts plain text
   (`PyPDF2` / `python-docx`), splits it into overlapping chunks, and embeds
   each chunk with Gemini's embedding model. The chunks + embeddings are kept
   server-side (in-memory, keyed by a `document_id`) — the browser only gets
   back the `document_id`, filename, character count, and chunk count, never
   the raw text.
3. **Configure** — user picks a title, difficulty (beginner / intermediate /
   advanced), question format (MCQ / short answer / fill-in-the-blank), and
   how many questions to generate.
4. **Generate (RAG)** — the browser sends the `document_id` + settings to
   `/api/generate` (auth required). Flask builds a retrieval query from the
   chosen difficulty/format, embeds it, ranks the document's chunks by cosine
   similarity, and keeps only the top passages — this is the retrieval step
   of RAG, replacing a blind truncation of the document with the passages
   actually relevant to the test being built. Those passages go into a
   level- and format-specific prompt sent to the Gemini generation API,
   which returns strict JSON. The generated test is saved to Supabase tagged
   with the user's id and returned to the browser. If embeddings are ever
   unavailable (e.g. network hiccup), generation still works by falling back
   to a truncated version of the full document.
5. **Take the test** — questions render as an interactive quiz (radio
   buttons for MCQ, text inputs for fill-in-the-blank, textareas for short
   answer), with a live progress bar.
6. **Submit & grade** — `/api/submit` (auth required) auto-grades MCQ and
   fill-in-the-blank answers, and returns model sample answers/key points
   for short-answer self-review. The attempt is logged to the `results`
   table with the user's id.
7. **Log out** — clears the stored session both client-side and via
   `supabase.auth.sign_out()`.

## Fixed: "authentication error" on login/signup
The Supabase Python client's default options spin up a background
auto-refresh thread that calls `signal.signal()`. Under Flask's reloader /
worker threads that call isn't running on the main thread, so it raised
`ValueError: signal only works in main thread of the main interpreter` —
which surfaced to users as a generic authentication failure on login/signup,
even with valid credentials. `app.py` now creates the Supabase client with
`ClientOptions(auto_refresh_token=False, persist_session=False)` (a
server-side client doesn't need browser-style session refresh) and the dev
server runs with `use_reloader=False`. Once Supabase auth succeeds, the
upload + question-generation dashboard (`#app-main`) is shown immediately in
place of the login/signup screen — this was already wired up in
`script.js`/`index.html`, it just never got there while auth was crashing.

## Notes / things you may want to extend
- The in-memory `DOCUMENT_STORE` used for RAG chunk/embedding storage is
  process-local and capped at 200 documents (oldest evicted first). For a
  multi-worker or multi-instance production deployment, back it with a
  persistent vector store instead (e.g. Postgres + the `pgvector` extension
  on your existing Supabase project).
- The `/api/tests` endpoint already lists saved tests — you can build a
  "past tests" page using it.
- Gemini model names are configurable via `GEMINI_MODEL` (generation) and
  `GEMINI_EMBEDDING_MODEL` (retrieval) in `.env`.
- File size is capped at 15MB. Retrieved RAG context sent to Gemini is
  trimmed to ~20k characters to keep prompts within limits — adjust
  `top_k` in `retrieve_relevant_chunks()` or the trim in `build_prompt()`
  in `app.py` if needed.
