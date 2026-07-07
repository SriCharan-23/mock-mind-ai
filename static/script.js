// =============================================================================
// ExamForge — frontend logic
// =============================================================================

// Kept as "examforge_session" on purpose so anyone with an existing logged-in
// session from before the rebrand doesn't get silently signed out.
const AUTH_STORAGE_KEY = "examforge_session";

const state = {
  documentId: null,    // returned by /api/upload once the doc is chunked + embedded (RAG index)
  charCount: 0,
  filename: "",
  level: "beginner",
  examType: "mcq",
  numQuestions: 5,
  test: null,          // { id, title, level, exam_type, questions }
  answers: {},          // { "0": "answer", ... }
  session: null,        // { access_token, refresh_token, user }
};

// ---------- session persistence ----------
function saveSession(session) {
  state.session = session;
  localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session));
}
function loadSession() {
  try {
    const raw = localStorage.getItem(AUTH_STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
function clearSession() {
  state.session = null;
  localStorage.removeItem(AUTH_STORAGE_KEY);
}
function authHeaders() {
  return state.session ? { Authorization: `Bearer ${state.session.access_token}` } : {};
}

// ---------- element refs ----------
const landingMain = document.getElementById("landing-main");
const authMain = document.getElementById("auth-main");
const appMain = document.getElementById("app-main");
const headerActions = document.getElementById("header-actions");
const userBadge = document.getElementById("user-badge");
const userAvatar = document.getElementById("user-avatar");
const userNameEl = document.getElementById("user-name");
const logoutBtn = document.getElementById("logout-btn");
const greetNameEl = document.getElementById("greet-name");

const landingLoginBtn = document.getElementById("landing-login-btn");
const landingSignupBtn = document.getElementById("landing-signup-btn");
const landingHeroCta = document.getElementById("landing-hero-cta");
const authBackBtn = document.getElementById("auth-back-btn");

const authTabs = document.querySelectorAll(".auth-tab");
const loginForm = document.getElementById("login-form");
const signupForm = document.getElementById("signup-form");
const loginError = document.getElementById("login-error");
const signupError = document.getElementById("signup-error");
const signupSuccess = document.getElementById("signup-success");

const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("file-input");
const dzInner = dropzone.querySelector(".dropzone-inner");
const dzFile = document.getElementById("dropzone-file");
const fileNameEl = document.getElementById("file-name");
const fileMetaEl = document.getElementById("file-meta");
const fileClearBtn = document.getElementById("file-clear");
const uploadError = document.getElementById("upload-error");

const testTitleInput = document.getElementById("test-title");
const levelSelect = document.getElementById("level-select");
const typeSelect = document.getElementById("type-select");
const qcountInput = document.getElementById("qcount");
const qcountLabel = document.getElementById("qcount-label");
const generateBtn = document.getElementById("generate-btn");
const generateError = document.getElementById("generate-error");

const loadingSection = document.getElementById("loading-section");
const testSection = document.getElementById("test-section");
const resultsSection = document.getElementById("results-section");

const testEyebrow = document.getElementById("test-eyebrow");
const testTitleDisplay = document.getElementById("test-title-display");
const questionsContainer = document.getElementById("questions-container");
const progressFill = document.getElementById("progress-fill");
const progressLabel = document.getElementById("progress-label");
const submitBtn = document.getElementById("submit-btn");

const stampMark = document.getElementById("stamp-mark");
const resultsTitle = document.getElementById("results-title");
const resultsScore = document.getElementById("results-score");
const resultsContainer = document.getElementById("results-container");
const restartBtn = document.getElementById("restart-btn");

// ---------- helpers ----------
function showError(el, msg) {
  el.textContent = msg;
  el.hidden = false;
}
function hideError(el) {
  el.hidden = true;
  el.textContent = "";
}
function setPanelVisible(section, visible) {
  section.hidden = !visible;
  if (visible) section.scrollIntoView({ behavior: "smooth", block: "start" });
}
function handleSessionExpired() {
  clearSession();
  showAuth();
}

// ---------- Auth: view switching ----------
function showLanding() {
  landingMain.hidden = false;
  authMain.hidden = true;
  appMain.hidden = true;
  headerActions.hidden = false;
  userBadge.hidden = true;
}
function showApp(user) {
  landingMain.hidden = true;
  authMain.hidden = true;
  appMain.hidden = false;
  headerActions.hidden = true;
  userBadge.hidden = false;
  const name = user.full_name || user.email || "You";
  userNameEl.textContent = name;
  userAvatar.textContent = name.trim().charAt(0).toUpperCase();
  greetNameEl.textContent = name;
}
function showAuth(tab = "login") {
  landingMain.hidden = true;
  authMain.hidden = false;
  appMain.hidden = true;
  headerActions.hidden = true;
  userBadge.hidden = true;
  document.querySelector(`.auth-tab[data-tab="${tab}"]`)?.click();
}

async function bootstrapAuth() {
  const saved = loadSession();
  if (!saved) { showLanding(); return; }
  state.session = saved;
  try {
    const res = await fetch("/api/auth/me", { headers: authHeaders() });
    if (!res.ok) throw new Error("invalid session");
    const user = await res.json();
    saveSession({ ...state.session, user });
    showApp(user);
  } catch {
    clearSession();
    showAuth();
  }
}

// ---------- Landing: nav + hero CTAs open the auth view ----------
landingLoginBtn.addEventListener("click", () => showAuth("login"));
landingSignupBtn.addEventListener("click", () => showAuth("signup"));
landingHeroCta.addEventListener("click", () => showAuth("signup"));
authBackBtn.addEventListener("click", () => showLanding());

// ---------- Auth: tab switching ----------
authTabs.forEach(tab => tab.addEventListener("click", () => {
  authTabs.forEach(t => t.classList.remove("active"));
  tab.classList.add("active");
  const which = tab.dataset.tab;
  loginForm.hidden = which !== "login";
  signupForm.hidden = which !== "signup";
  hideError(loginError);
  hideError(signupError);
  signupSuccess.hidden = true;
}));

// ---------- Auth: login ----------
loginForm.addEventListener("submit", async e => {
  e.preventDefault();
  hideError(loginError);
  const email = document.getElementById("login-email").value.trim();
  const password = document.getElementById("login-password").value;
  const btn = loginForm.querySelector(".btn-auth-submit");
  const label = btn.querySelector(".btn-label");
  btn.disabled = true;
  label.textContent = "Logging in…";

  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Login failed.");
    saveSession(data);
    showApp(data.user);
  } catch (err) {
    showError(loginError, err.message);
  } finally {
    btn.disabled = false;
    label.textContent = "Log in";
  }
});

// ---------- Auth: signup ----------
signupForm.addEventListener("submit", async e => {
  e.preventDefault();
  hideError(signupError);
  signupSuccess.hidden = true;
  const full_name = document.getElementById("signup-name").value.trim();
  const email = document.getElementById("signup-email").value.trim();
  const password = document.getElementById("signup-password").value;
  const btn = signupForm.querySelector(".btn-auth-submit");
  const label = btn.querySelector(".btn-label");
  btn.disabled = true;
  label.textContent = "Creating account…";

  try {
    const res = await fetch("/api/auth/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full_name, email, password }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Sign up failed.");

    if (data.requires_email_confirmation) {
      signupSuccess.textContent = data.message;
      signupSuccess.hidden = false;
      signupForm.reset();
    } else {
      saveSession(data);
      showApp(data.user);
    }
  } catch (err) {
    showError(signupError, err.message);
  } finally {
    btn.disabled = false;
    label.textContent = "Create account";
  }
});

// ---------- Auth: logout ----------
logoutBtn.addEventListener("click", async () => {
  try {
    await fetch("/api/auth/logout", { method: "POST", headers: authHeaders() });
  } catch {
    // ignore network errors on logout — we clear locally regardless
  }
  clearSession();
  location.reload();
});

bootstrapAuth();

// ---------- Dashboard option cards: File / Link / Text ----------
const cardFile = document.getElementById("card-file");
const cardLink = document.getElementById("card-link");
const cardText = document.getElementById("card-text");
const uploadSection = document.getElementById("upload-section");
const configSection = document.getElementById("config-section");

function revealWorkspace() {
  uploadSection.hidden = false;
  configSection.hidden = false;
  uploadSection.scrollIntoView({ behavior: "smooth", block: "start" });
}

// File card -> reveals the existing upload/dropzone flow, unchanged below.
cardFile.addEventListener("click", () => {
  revealWorkspace();
  fileInput.click();
});

// Link / Text cards -> open their modals.
const linkModal = document.getElementById("link-modal");
const textModal = document.getElementById("text-modal");
cardLink.addEventListener("click", () => linkModal.classList.remove("hidden"));
cardText.addEventListener("click", () => textModal.classList.remove("hidden"));

document.querySelectorAll("[data-close-modal]").forEach(btn =>
  btn.addEventListener("click", () => btn.closest(".modal-overlay").classList.add("hidden"))
);
document.querySelectorAll(".modal-overlay").forEach(overlay =>
  overlay.addEventListener("click", e => {
    if (e.target === overlay) overlay.classList.add("hidden");
  })
);

// ----- LINK: frontend UI wired to a placeholder backend endpoint -----------
const linkForm = document.getElementById("link-form");
const linkError = document.getElementById("link-error");
linkForm.addEventListener("submit", async e => {
  e.preventDefault();
  hideError(linkError);
  const url = document.getElementById("link-input").value.trim();

  try {
    // TODO(backend): implement POST /api/ingest/link in app.py. It should
    // fetch the URL server-side, strip it down to readable text (e.g. with
    // the `trafilatura` package), then reuse the exact same chunk_text() /
    // embed_texts() / _store_document() helpers /api/upload already uses,
    // and return the same {document_id, filename, char_count, chunk_count,
    // rag_enabled} shape — this code needs zero changes once that's live.
    const res = await fetch("/api/ingest/link", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ url }),
    });
    if (res.status === 401) return handleSessionExpired();
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "This isn't wired up on the backend yet.");

    state.documentId = data.document_id;
    state.charCount = data.char_count;
    state.filename = data.filename;
    linkModal.classList.add("hidden");
    revealWorkspace();
    fileMetaEl.textContent = `${data.char_count.toLocaleString()} characters from link — ${data.chunk_count} chunks`;
    fileNameEl.textContent = url;
    dzInner.hidden = true;
    dzFile.hidden = false;
    generateBtn.disabled = false;
    if (!testTitleInput.value.trim()) testTitleInput.value = "Article notes";
  } catch (err) {
    showError(linkError, err.message);
  }
});

// ----- TEXT: frontend UI wired to a placeholder backend endpoint -----------
const textForm = document.getElementById("text-form");
const textError = document.getElementById("text-error");
textForm.addEventListener("submit", async e => {
  e.preventDefault();
  hideError(textError);
  const text = document.getElementById("text-input").value.trim();

  if (text.length < 50) {
    showError(textError, "Please paste at least a few sentences of text.");
    return;
  }

  try {
    // TODO(backend): implement POST /api/ingest/text in app.py. No
    // extraction step is needed here — just:
    //   chunks = chunk_text(text); embeddings = embed_texts(chunks)
    //   doc_id = _store_document({user_id: g.user.id, filename: "Pasted text",
    //                             full_text: text, chunks, embeddings})
    // then return the same shape /api/upload returns.
    const res = await fetch("/api/ingest/text", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ text }),
    });
    if (res.status === 401) return handleSessionExpired();
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "This isn't wired up on the backend yet.");

    state.documentId = data.document_id;
    state.charCount = data.char_count;
    state.filename = data.filename;
    textModal.classList.add("hidden");
    revealWorkspace();
    fileMetaEl.textContent = `${data.char_count.toLocaleString()} characters from pasted text — ${data.chunk_count} chunks`;
    fileNameEl.textContent = "Pasted text";
    dzInner.hidden = true;
    dzFile.hidden = false;
    generateBtn.disabled = false;
    if (!testTitleInput.value.trim()) testTitleInput.value = "Pasted notes";
  } catch (err) {
    showError(textError, err.message);
  }
});

// ----- ASK AI ASSISTANT bar: wired to the real /api/chat endpoint ---------
const askInput = document.getElementById("ask-input");
const askMode = document.getElementById("ask-mode");
const askSendBtn = document.getElementById("ask-send-btn");
const chatLog = document.getElementById("chat-log");

document.getElementById("ask-send-btn").addEventListener("click", sendAskAssistant);
askInput.addEventListener("keydown", e => { if (e.key === "Enter") sendAskAssistant(); });

function appendChatBubble(role, text) {
  chatLog.hidden = false;
  const bubble = document.createElement("div");
  bubble.className = `chat-bubble chat-bubble-${role}`;
  bubble.textContent = text;
  chatLog.appendChild(bubble);
  chatLog.scrollTop = chatLog.scrollHeight;
}

async function sendAskAssistant() {
  const message = askInput.value.trim();
  if (!message) return;

  appendChatBubble("user", message);
  askInput.value = "";
  askSendBtn.disabled = true;

  const thinkingBubble = document.createElement("div");
  thinkingBubble.className = "chat-bubble chat-bubble-assistant chat-bubble-pending";
  thinkingBubble.textContent = "Thinking...";
  chatLog.appendChild(thinkingBubble);
  chatLog.scrollTop = chatLog.scrollHeight;

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        message,
        mode: askMode.value,
        document_id: state.documentId, // null if nothing uploaded yet — backend answers generally
      }),
    });
    if (res.status === 401) { thinkingBubble.remove(); return handleSessionExpired(); }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "The assistant couldn't respond.");
    thinkingBubble.remove();
    appendChatBubble("assistant", data.reply);
  } catch (err) {
    thinkingBubble.remove();
    appendChatBubble("assistant", `⚠️ ${err.message}`);
  } finally {
    askSendBtn.disabled = false;
  }
}

// ---------- Upload / drag & drop ----------
["dragenter", "dragover"].forEach(evt =>
  dropzone.addEventListener(evt, e => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  })
);
["dragleave", "drop"].forEach(evt =>
  dropzone.addEventListener(evt, e => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
  })
);
dropzone.addEventListener("drop", e => {
  const file = e.dataTransfer.files[0];
  if (file) handleFile(file);
});
dropzone.addEventListener("click", () => {
  if (dzFile.hidden === false) return; // already have a file, click X to remove
  fileInput.click();
});
fileInput.addEventListener("change", () => {
  if (fileInput.files[0]) handleFile(fileInput.files[0]);
});
fileClearBtn.addEventListener("click", e => {
  e.stopPropagation();
  resetFile();
});

function resetFile() {
  state.documentId = null;
  state.charCount = 0;
  state.filename = "";
  fileInput.value = "";
  dzFile.hidden = true;
  dzInner.hidden = false;
  generateBtn.disabled = true;
  hideError(uploadError);
}

async function handleFile(file) {
  hideError(uploadError);
  dzInner.hidden = true;
  dzFile.hidden = false;
  fileNameEl.textContent = file.name;
  fileMetaEl.textContent = "Reading document & indexing for retrieval (RAG)…";
  generateBtn.disabled = true;

  const formData = new FormData();
  formData.append("file", file);

  try {
    const res = await fetch("/api/upload", { method: "POST", headers: authHeaders(), body: formData });
    const data = await res.json();

    if (res.status === 401) return handleSessionExpired();
    if (!res.ok) throw new Error(data.error || "Upload failed.");

    state.documentId = data.document_id;
    state.charCount = data.char_count;
    state.filename = data.filename;

    const ragNote = data.rag_enabled
      ? `${data.chunk_count} passages embedded for retrieval`
      : `retrieval index unavailable — using full-document context`;
    fileMetaEl.textContent = `${data.char_count.toLocaleString()} characters extracted — ${ragNote}`;
    generateBtn.disabled = false;

    if (!testTitleInput.value.trim()) {
      testTitleInput.value = file.name.replace(/\.[^/.]+$/, "");
    }
  } catch (err) {
    fileMetaEl.textContent = "Extraction failed";
    showError(uploadError, err.message);
    generateBtn.disabled = true;
  }
}

// ---------- Segmented controls ----------
function wireSegmented(container, onSelect) {
  container.addEventListener("click", e => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    [...container.children].forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    onSelect(btn.dataset.value);
  });
}
wireSegmented(levelSelect, val => (state.level = val));
wireSegmented(typeSelect, val => (state.examType = val));

qcountInput.addEventListener("input", () => {
  state.numQuestions = parseInt(qcountInput.value, 10);
  qcountLabel.textContent = state.numQuestions;
});

// ---------- Generate ----------
generateBtn.addEventListener("click", async () => {
  hideError(generateError);

  if (!state.documentId || state.charCount < 50) {
    showError(generateError, "Please upload a document with enough text first.");
    return;
  }

  setPanelVisible(loadingSection, true);
  generateBtn.disabled = true;

  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        document_id: state.documentId,
        level: state.level,
        exam_type: state.examType,
        num_questions: state.numQuestions,
        title: testTitleInput.value.trim() || "Untitled Test",
      }),
    });
    if (res.status === 401) { setPanelVisible(loadingSection, false); return handleSessionExpired(); }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Generation failed.");

    state.test = data;
    state.answers = {};
    renderTest();
    setPanelVisible(loadingSection, false);
    setPanelVisible(testSection, true);
  } catch (err) {
    setPanelVisible(loadingSection, false);
    showError(generateError, err.message);
  } finally {
    generateBtn.disabled = false;
  }
});

// ---------- Render test ----------
function renderTest() {
  const { title, level, exam_type, questions } = state.test;

  testEyebrow.textContent = `${capitalize(level)} · ${examTypeLabel(exam_type)}`;
  testTitleDisplay.textContent = title;
  questionsContainer.innerHTML = "";

  questions.forEach((q, idx) => {
    const card = document.createElement("div");
    card.className = "q-card";

    const number = document.createElement("span");
    number.className = "q-number";
    number.textContent = `Question ${idx + 1} of ${questions.length}`;
    card.appendChild(number);

    const qText = document.createElement("p");
    qText.className = "q-text";
    qText.textContent = q.question;
    card.appendChild(qText);

    if (exam_type === "mcq") {
      const optWrap = document.createElement("div");
      optWrap.className = "q-options";
      (q.options || []).forEach(opt => {
        const label = document.createElement("label");
        label.className = "q-option";
        label.innerHTML = `<input type="radio" name="q${idx}"><span></span>`;
        label.querySelector("span").textContent = opt;
        const input = label.querySelector("input");
        input.addEventListener("change", () => {
          state.answers[idx] = opt;
          optWrap.querySelectorAll(".q-option").forEach(o => o.classList.remove("selected"));
          label.classList.add("selected");
          updateProgress();
        });
        optWrap.appendChild(label);
      });
      card.appendChild(optWrap);
    } else if (exam_type === "fill_blank") {
      const input = document.createElement("input");
      input.type = "text";
      input.className = "q-fillblank";
      input.placeholder = "Type your answer…";
      input.addEventListener("input", () => {
        state.answers[idx] = input.value;
        updateProgress();
      });
      card.appendChild(input);
      if (q.hint) {
        const hint = document.createElement("p");
        hint.className = "q-hint";
        hint.textContent = `Hint: ${q.hint}`;
        card.appendChild(hint);
      }
    } else { // short_answer
      const textarea = document.createElement("textarea");
      textarea.className = "q-textarea";
      textarea.placeholder = "Write your answer…";
      textarea.addEventListener("input", () => {
        state.answers[idx] = textarea.value;
        updateProgress();
      });
      card.appendChild(textarea);
    }

    questionsContainer.appendChild(card);
  });

  updateProgress();
}

function updateProgress() {
  const total = state.test.questions.length;
  const answered = Object.values(state.answers).filter(v => v && v.trim && v.trim() !== "").length
                  || Object.values(state.answers).filter(v => v).length;
  const pct = Math.round((answered / total) * 100);
  progressFill.style.width = `${pct}%`;
  progressLabel.textContent = `${answered} / ${total} answered`;
}

function capitalize(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
function examTypeLabel(t) {
  return { mcq: "Multiple Choice", short_answer: "Short Answer", fill_blank: "Fill in the Blank" }[t] || t;
}

// ---------- Submit ----------
submitBtn.addEventListener("click", async () => {
  submitBtn.disabled = true;
  submitBtn.querySelector(".btn-label").textContent = "Grading…";

  try {
    const res = await fetch("/api/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        test_id: state.test.id,
        questions: state.test.questions,
        answers: state.answers,
        exam_type: state.test.exam_type,
      }),
    });
    if (res.status === 401) return handleSessionExpired();
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Scoring failed.");

    renderResults(data);
    setPanelVisible(testSection, false);
    setPanelVisible(resultsSection, true);
  } catch (err) {
    alert(err.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.querySelector(".btn-label").textContent = "Submit answers";
  }
});

function renderResults(data) {
  resultsTitle.textContent = state.test.title;
  resultsContainer.innerHTML = "";

  if (data.auto_gradable) {
    const pct = Math.round((data.correct / data.total) * 100);
    stampMark.textContent = `${pct}%`;
    stampMark.classList.toggle("low", pct < 50);
    resultsScore.textContent = `${data.correct} / ${data.total} correct`;
  } else {
    stampMark.textContent = "✓";
    resultsScore.textContent = `${data.total} questions — self-review against sample answers below`;
  }

  data.results.forEach((r, idx) => {
    const card = document.createElement("div");
    card.className = "result-card";
    if (data.auto_gradable) card.classList.add(r.is_correct ? "correct" : "incorrect");

    let html = `<p class="result-q">${idx + 1}. ${escapeHtml(r.question)}</p>`;
    html += `<p class="result-row"><b>Your answer:</b> ${escapeHtml(r.user_answer || "—")}</p>`;

    if (data.exam_type === "mcq" || data.exam_type === "fill_blank") {
      html += `<p class="result-row"><b>Correct answer:</b> ${escapeHtml(r.correct_answer)} — `
            + `<span class="${r.is_correct ? "tag-correct" : "tag-incorrect"}">${r.is_correct ? "Correct" : "Incorrect"}</span></p>`;
      if (r.explanation) html += `<p class="result-explain">${escapeHtml(r.explanation)}</p>`;
    } else {
      html += `<p class="result-row"><b>Sample answer:</b> ${escapeHtml(r.sample_answer)}</p>`;
      if (r.key_points && r.key_points.length) {
        html += `<ul class="key-points">${r.key_points.map(kp => `<li>${escapeHtml(kp)}</li>`).join("")}</ul>`;
      }
    }

    card.innerHTML = html;
    resultsContainer.appendChild(card);
  });
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str ?? "";
  return div.innerHTML;
}

// ---------- Restart ----------
restartBtn.addEventListener("click", () => {
  setPanelVisible(resultsSection, false);
  setPanelVisible(document.getElementById("upload-section"), true);
  document.getElementById("upload-section").scrollIntoView({ behavior: "smooth" });
});
