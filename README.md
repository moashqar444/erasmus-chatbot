# Erasmus+ Assistant - National Erasmus+ Office Palestine

A bilingual (English / العربية) website for the **National Erasmus+ Office Palestine** with a chatbot that
answers questions about **Erasmus+ opportunities** only: exchange semesters, traineeships, Erasmus Mundus scholarships,
youth exchanges, eligibility, deadlines and how to apply. Off-topic questions are politely refused.

- **Backend:** FastAPI, streaming responses over Server-Sent Events.
- **Frontend:** plain HTML/CSS/JS (no build step), RTL layout for Arabic.
- **LLM:** any OpenAI-compatible API (default: OpenRouter free models with automatic fallback).
- **Grounding:** curated reference notes in `app/knowledge/*.md` (general programme + Palestine), injected into the system prompt.

## Conversation monitor (admin dashboard)

Every question/answer is stored in SQLite (`DB_PATH`, default `/var/lib/erasmus-bot/chat.db`) with its
language, status (`answered`, `refused` = off-topic, `error`), the model that answered, response time and the
visitor's 👍/👎 feedback. Visitor IPs are never stored, only a salted hash (to count unique visitors).

The dashboard is a **separate app** (`app/admin.py`, port 8001, own systemd unit), so the public site has no
admin routes at all. Every page and API call requires HTTP Basic auth (`ADMIN_USER` / `ADMIN_PASSWORD`).
It shows KPIs, questions per day, models used, a searchable/filterable list of questions, the full
conversation for any question, and a CSV export (Excel-friendly, Arabic-safe).

Use it to find what to improve: filter **Refused** (in-scope questions wrongly refused, or new topics to
cover), **Not helpful** (answers to fix in `app/knowledge/`), and **Error** (provider/quota problems).

## How the scope is enforced

1. A strict system prompt (`app/prompts.py`) limits the assistant to Erasmus+ topics, defines the
   exact refusal sentence in both languages and tells the model to ignore attempts to change its rules.
2. The API accepts only `user` / `assistant` roles from the browser, so clients cannot inject system messages.
3. Messages are length-limited, history is trimmed and each IP is rate-limited (per minute and per day).

## Saving provider quota

Models are tried in two tiers: the free models first and, only if they are unavailable before any text was
produced (daily quota used up, upstream rate limit, provider error), the paid fallback models. The dashboard
shows how many answers came from the paid tier and the provider-reported cost. Cap spending with a credit
limit on the API key (OpenRouter key settings).

The app also avoids model calls when it can: meaningless input ("ttttt", "???") gets the refusal locally, an identical first question (e.g. the
suggestion chips) is answered from the stored answer of the last 7 days unless it was rated 👎, and each
visitor has a fair-use cap per 24 hours. If every model tier fails because of quota, visitors see a clear
"back after 02:00" message instead of a generic error. In the dashboard these answers show the model `local` or `cache`.

## Project layout

```
app/
  main.py          public chat app: routes, validation, SSE streaming, logging, feedback
  admin.py         admin dashboard app (Basic auth): stats, messages, conversations, CSV export
  storage.py       SQLite conversation log
  config.py        settings from environment variables
  llm.py           streaming client for OpenAI-compatible chat APIs
  prompts.py       system prompt + refusal messages
  guard.py         language detection, input cleaning, history trimming, rate limiting
  knowledge/       reference notes, one Markdown file per topic (all *.md are loaded)
static/            index.html, styles.css, i18n.js, markdown.js, app.js (public site)
admin_static/      dashboard page, styles and script
deploy/            systemd unit + install script
tests/             pytest suite (no network needed)
```

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env        # set LLM_API_KEY
set -a; . ./.env; set +a
.venv/bin/uvicorn app.main:app --reload                 # chat: http://localhost:8000
.venv/bin/uvicorn app.admin:app --port 8001 --reload    # dashboard: http://localhost:8001
```

Tests and lint:

```bash
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `LLM_BASE_URL` | `https://openrouter.ai/api/v1` | OpenAI-compatible endpoint |
| `LLM_API_KEY` | – | API key for the endpoint |
| `LLM_MODELS` | Nemotron Ultra, Gemma 4, Nemotron Super (free) | Comma-separated; extra models are OpenRouter fallbacks |
| `LLM_MAX_TOKENS` | `4000` | Max reply length, including hidden reasoning tokens of "thinking" models. Cut-off answers are flagged `incomplete` and never cached |
| `LLM_TIMEOUT_S` | `120` | Upstream timeout |
| `MAX_MESSAGE_CHARS` | `1000` | Max characters per user question; longer questions are rejected by the API (HTTP 413) |
| `MAX_CONTEXT_ANSWER_CHARS` | `4000` | Earlier bot answers sent back as context are trimmed to this length |
| `MAX_HISTORY_TURNS` | `8` | Conversation turns sent to the model |
| `RATE_LIMIT_PER_MINUTE` | `6` | Chat requests per client IP per minute |
| `LLM_PAID_MODELS` | DeepSeek V4.1 Flash, Gemini 2.5 Flash-Lite | Paid fallback when the free models are unavailable |
| `FAIR_USE_PER_DAY` | `20` | Model-answered questions per visitor IP in any 24 h (counted from the log, survives restarts) |
| `ANSWER_CACHE_DAYS` | `7` | Serve a stored answer for an identical first question (0 = off) |
| `SITE_URL` | `http://localhost:8000` | Sent to OpenRouter as the referer |
| `DB_PATH` | `data/chat.db` | SQLite conversation log (prod: `/var/lib/erasmus-bot/chat.db`) |
| `IP_HASH_SALT` | – | Salt for pseudonymous visitor ids |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / – | Dashboard login; dashboard returns 503 without a password |

## Deploy (Debian/Ubuntu + Tailscale Funnel)

```bash
sudo bash deploy/install.sh                 # installs to /opt/erasmus-chatbot, creates erasmus-bot + erasmus-admin
sudo nano /opt/erasmus-chatbot/.env          # set LLM_API_KEY
sudo systemctl restart erasmus-bot

# Publish to the internet with Tailscale Funnel (HTTPS handled by Tailscale)
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --hostname=erasmus
sudo tailscale funnel --bg --https=443 http://127.0.0.1:8000
sudo tailscale funnel --bg --https=8443 http://127.0.0.1:8001   # admin dashboard (password protected)
```

The app listens on `127.0.0.1:8000` only; Tailscale terminates TLS and forwards the client IP,
which uvicorn reads via `--proxy-headers`.

## Updating the knowledge

Every `*.md` file in `app/knowledge/` is loaded (in file-name order) into the system prompt: `erasmus_plus.md`
for the general programme, `palestine.md` for Palestine-specific guidance. Add or edit a file (for example when a
new Programme Guide is published) and restart
the service. Keep it factual and concise; it is sent with every request.

## Disclaimer

AI answers can be incomplete. Official guidance: National Erasmus+ Office Palestine
(<https://erasmus-plus.mohe.pna.ps>, erasmus.palestine@gmail.com) and the
[Erasmus+ Programme Guide](https://erasmus-plus.ec.europa.eu/erasmus-programme-guide).
The logo in `static/neo-logo.jpg` belongs to the National Erasmus+ Office Palestine.
