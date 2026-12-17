/* Chat UI: language switching, history and streaming responses over SSE. */
"use strict";

const els = {
  messages: document.getElementById("messages"),
  suggestions: document.getElementById("suggestions"),
  form: document.getElementById("chat-form"),
  input: document.getElementById("input"),
  send: document.getElementById("send"),
  toggle: document.getElementById("lang-toggle"),
};

const ARABIC = /[\u0600-\u06FF]/;
const state = {
  lang: localStorage.getItem("lang") || ((navigator.language || "").startsWith("ar") ? "ar" : "en"),
  history: [],
  busy: false,
  conversationId: crypto.randomUUID ? crypto.randomUUID() : `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`,
};

const t = (key) => I18N[state.lang][key];

function applyLanguage() {
  document.documentElement.lang = state.lang;
  document.documentElement.dir = state.lang === "ar" ? "rtl" : "ltr";
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  els.toggle.textContent = t("toggle");
  document.title = t("pageTitle");
  renderSuggestions();
  if (!state.history.length) {
    els.messages.innerHTML = "";
    addBubble("assistant", t("welcome"));
  }
}

function renderSuggestions() {
  els.suggestions.innerHTML = "";
  if (state.history.length) return;
  for (const text of t("suggestions")) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip";
    chip.textContent = text;
    chip.addEventListener("click", () => ask(text));
    els.suggestions.appendChild(chip);
  }
}

function addBubble(role, text) {
  const bubble = document.createElement("div");
  bubble.className = `bubble ${role}`;
  bubble.dir = "auto";
  setBubbleText(bubble, role, text);
  els.messages.appendChild(bubble);
  scrollToEnd();
  return bubble;
}

function setBubbleText(bubble, role, text) {
  if (role === "user") bubble.textContent = text;
  else bubble.innerHTML = renderMarkdown(text);
  bubble.dir = ARABIC.test(text) ? "rtl" : "auto";
}

function addFeedback(bubble, messageId) {
  const bar = document.createElement("div");
  bar.className = "feedback";
  for (const [rating, icon, label] of [[1, "👍", "helpful"], [-1, "👎", "notHelpful"]]) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = icon;
    button.title = t(label);
    button.setAttribute("aria-label", t(label));
    button.addEventListener("click", async () => {
      bar.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      button.classList.add("chosen");
      await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_id: messageId, conversation_id: state.conversationId, rating }),
      }).catch(() => {});
    });
    bar.appendChild(button);
  }
  bubble.after(bar);
  scrollToEnd();
}

function scrollToEnd() {
  els.messages.scrollTop = els.messages.scrollHeight;
}

function setBusy(busy) {
  state.busy = busy;
  els.send.disabled = busy;
  els.input.disabled = busy;
}

/* Parse a text/event-stream body and call onEvent(event, data) for each message. */
async function readSSE(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      onEvent(event, data ? JSON.parse(data) : "");
    }
  }
}

async function ask(question) {
  question = question.trim();
  if (!question || state.busy) return;

  state.history.push({ role: "user", content: question });
  addBubble("user", question);
  renderSuggestions();
  els.input.value = "";
  autoResize();
  setBusy(true);

  const bubble = addBubble("assistant", "");
  bubble.classList.add("pending");
  bubble.textContent = t("thinking");
  let answer = "";
  let failed = false;
  let messageId = null;

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: state.history, conversation_id: state.conversationId }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("network"));
    }
    await readSSE(response, (event, data) => {
      if (event === "token") {
        answer += data;
        bubble.classList.remove("pending");
        setBubbleText(bubble, "assistant", answer);
        scrollToEnd();
      } else if (event === "meta") {
        messageId = data.message_id;
      } else if (event === "error") {
        failed = true;
        bubble.classList.remove("pending");
        bubble.classList.add("error");
        setBubbleText(bubble, "assistant", data);
      }
    });
    if (!answer && !failed) throw new Error(t("network"));
  } catch (err) {
    failed = true;
    bubble.classList.remove("pending");
    bubble.classList.add("error");
    bubble.textContent = err.message || t("network");
  }

  if (failed || !answer) state.history.pop();  // let the user retry the same question
  else {
    state.history.push({ role: "assistant", content: answer });
    if (messageId) addFeedback(bubble, messageId);
  }
  setBusy(false);
  els.input.focus();
}

function autoResize() {
  els.input.style.height = "auto";
  els.input.style.height = `${Math.min(els.input.scrollHeight, 160)}px`;
  els.input.style.overflowY = els.input.scrollHeight > 160 ? "auto" : "hidden";
}

els.form.addEventListener("submit", (e) => { e.preventDefault(); ask(els.input.value); });
els.input.addEventListener("input", autoResize);
els.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); els.form.requestSubmit(); }
});
els.toggle.addEventListener("click", () => {
  state.lang = state.lang === "ar" ? "en" : "ar";
  localStorage.setItem("lang", state.lang);
  applyLanguage();
});

applyLanguage();
