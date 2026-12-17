# Erasmus+ Assistant - National Erasmus+ Office Palestine

A bilingual (English / العربية) website for the **National Erasmus+ Office Palestine** with a chatbot that
answers questions about **Erasmus+ opportunities** only: exchange semesters, traineeships, Erasmus Mundus scholarships,
youth exchanges, eligibility, deadlines and how to apply. Off-topic questions are politely refused.

- **Backend:** FastAPI, streaming responses over Server-Sent Events.
- **Frontend:** plain HTML/CSS/JS (no build step), RTL layout for Arabic.
- **LLM:** any OpenAI-compatible API (default: OpenRouter free models with automatic fallback).
- **Grounding:** curated reference notes in `app/knowledge/*.md` (general programme + Palestine), injected into the system prompt.

## How the scope is enforced

1. A strict system prompt (`app/prompts.py`) limits the assistant to Erasmus+ topics, defines the
   exact refusal sentence in both languages and tells the model to ignore attempts to change its rules.
2. The API accepts only `user` / `assistant` roles from the browser, so clients cannot inject system messages.
3. Messages are length-limited, history is trimmed and each IP is rate-limited.

## Project layout

```
app/
  main.py          FastAPI app: routes, request validation, SSE streaming
  config.py        settings from environment variables
  llm.py           streaming client for OpenAI-compatible chat APIs
  prompts.py       system prompt + refusal messages
  guard.py         language detection, input cleaning, history trimming, rate limiting
  knowledge/       reference notes, one Markdown file per topic (all *.md are loaded)
static/            index.html, styles.css, i18n.js, markdown.js, app.js
deploy/            systemd unit + install script
tests/             pytest suite (no network needed)
```

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env        # set LLM_API_KEY
set -a; . ./.env; set +a
.venv/bin/uvicorn app.main:app --reload
# open http://localhost:8000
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
| `LLM_MAX_TOKENS` | `1200` | Max reply length |
| `LLM_TIMEOUT_S` | `120` | Upstream timeout |
| `MAX_MESSAGE_CHARS` | `1000` | Max characters per message |
| `MAX_HISTORY_TURNS` | `8` | Conversation turns sent to the model |
| `RATE_LIMIT_PER_MINUTE` | `6` | Chat requests per client IP per minute |
| `SITE_URL` | `http://localhost:8000` | Sent to OpenRouter as the referer |

## Deploy (Debian/Ubuntu + Tailscale Funnel)

```bash
sudo bash deploy/install.sh                 # installs to /opt/erasmus-chatbot, creates the systemd service
sudo nano /opt/erasmus-chatbot/.env          # set LLM_API_KEY
sudo systemctl restart erasmus-bot

# Publish to the internet with Tailscale Funnel (HTTPS handled by Tailscale)
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --hostname=erasmus
sudo tailscale funnel --bg --https=443 http://127.0.0.1:8000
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
