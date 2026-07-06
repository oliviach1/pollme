<p align="center"><img src="docs/pollme_logo.png" alt="PollMe" width="360"></p>

# PollMe: Multi-Agent Political Policy Quiz App

A multi-agent quiz app that helps users discover which political candidates
align with their views — by **testing what candidates have actually said**,
not by recommending who to vote for. Built with Google ADK and a custom MCP
server for the Kaggle **AI Agents Intensive: Vibe Coding Capstone Project**.

**Capstone submission:** [Kaggle writeup](ADD_WRITEUP_LINK) · [Demo video](https://youtu.be/YWW49vehAdk)

**Author:** Olivia Chakraborty · **License:** Apache 2.0

The app asks 5 neutral, anonymized policy questions sourced directly from
candidate platforms via an MCP server. It then scores how closely the user's
answers match each candidate and explains every alignment claim with a
citation.

> **Rubric mapping** — see the table at the bottom for exactly which file/line
> covers each required key concept.

---

## The Problem

Most "compare the candidates" tools either present raw policy text (overwhelming)
or produce a partisan recommendation (untrustworthy). Neither actually helps
someone test and calibrate their own understanding of where the candidates
stand.

PollMe solves this with a blind quiz: the user responds to anonymized policy
positions without seeing candidate names, which forces engagement with the
content rather than brand recognition.

## Architecture

![PollMe architecture](docs/pollme_architecture.png)

<details>
<summary>Same architecture as a Mermaid diagram</summary>

```mermaid
graph TD
    User([Web User]) <--> FastAPI[FastAPI Server<br/>server.py]

    subgraph "ADK Multi-Agent System"
        subgraph "Election Search Pipeline — SequentialAgent"
            SHA[SearchHelperAgent<br/>Identifies matching elections]
            RA[ResearchAgent<br/>Fetches MCP + web policy data]
            SHA -->|election names| RA
        end

        subgraph "Quiz Generation Pipeline — SequentialAgent"
            QGA[QuizGeneratorAgent<br/>Drafts 5 anonymous MCQs]
            BRA[BiasReviewAgent<br/>Audits every option for bias]
            QGA -->|draft quiz JSON| BRA
        end

        REA[ResultsExplanationAgent<br/>Calculates alignment + cites sources]
    end

    subgraph "MCP Layer"
        MCP[CandidatePolicyServer<br/>mcp_server.py — FastMCP<br/>search_elections / get_candidates / get_policies]
    end

    FastAPI -->|/api/elections| SHA
    RA <-->|stdio transport| MCP
    FastAPI -->|/api/start-quiz| QGA
    FastAPI -->|/api/submit-quiz| REA
    REA <-->|stdio transport| MCP
```

</details>

### The 5 Specialized Agents

| Agent | Pipeline Stage | Role |
|---|---|---|
| `SearchHelperAgent` | Search — Stage 1 | Converts a free-text query into structured election names |
| `ResearchAgent` | Search — Stage 2 | Fetches candidate policy data from MCP server or web |
| `QuizGeneratorAgent` | Quiz — Stage 1 | Drafts 5 anonymized MCQ questions from policy data |
| `BiasReviewAgent` | Quiz — Stage 2 | Audits every option for loaded/leading language and rewrites it |
| `ResultsExplanationAgent` | Results (standalone) | Calculates alignment %, explains every match, requires citations |

### Why two SequentialAgent pipelines instead of one big agent

Keeping generation and review as **separate agents in sequence** means the
reviewer sees the generator's final output — not its chain-of-thought — and
has no shared context that could make it overlook bias. Same reasoning applies
to search: SearchHelperAgent is scoped to naming elections; ResearchAgent is
the only one with tool access. Limiting tool access to one agent per pipeline
reduces the blast radius of a prompt injection attempt.

---

## Security Features

| Feature | File | What it does |
|---|---|---|
| No secrets in source | `.gitignore`, `.env.example` | `.env` is gitignored; real keys never committed |
| Secret Manager deploy | `scripts/deploy_cloud_run.sh` | Cloud Run deployment reads secrets from GCP Secret Manager, not env baked into image |
| Pydantic input validation | `security.py` — `QuizStartRequest`, `QuizSubmission` | Enforces structure, length bounds, and character-set rules on every API input |
| Prompt injection detection | `security.py` — `sanitize_and_check_injection()` | Scans user-supplied text against a blocklist of override/jailbreak markers before it reaches an agent |
| Citation verification | `security.py` — `verify_citations()`, `server.py` | Post-processes `ResultsExplanationAgent` output to confirm every alignment claim is accompanied by a source citation from the MCP database |
| Non-root container | `Dockerfile` | App runs as `myuser`, not root, inside the container |
| CORS locked for prod | `server.py` | Local dev allows `*`; `ENV_MODE=prod` requires explicit comma-separated `CORS_ALLOWED_ORIGINS` |

---

## Setup

### Prerequisites
- Python 3.10+
- A [Google AI Studio](https://aistudio.google.com/) API key (`GEMINI_API_KEY`)
- *(Optional)* A [Brave Search](https://brave.com/search/api/) API key for live web search

### 1. Configure environment
```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY (and optionally BRAVE_SEARCH_API_KEY)
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Run

**ADK Dev UI** (recommended for demo — shows live agent graph + call traces):
```bash
./scripts/run_local.sh web
# Open http://localhost:8000
```

**Interactive terminal** (Agent Skills CLI pattern):
```bash
./scripts/run_local.sh run
# or directly: adk run pollme_agent
```

**Full FastAPI web app** (with frontend):
```bash
./scripts/run_local.sh app
# Open http://localhost:8000
```

---

## Deployment (Google Cloud Run)

```bash
# 1. Create secrets in GCP (first time only):
gcloud secrets create GEMINI_API_KEY --replication-policy=automatic
echo -n "YOUR_ACTUAL_KEY" | gcloud secrets versions add GEMINI_API_KEY --data-file=-
gcloud secrets create BRAVE_SEARCH_API_KEY --replication-policy=automatic
echo -n "YOUR_ACTUAL_KEY" | gcloud secrets versions add BRAVE_SEARCH_API_KEY --data-file=-

# 2. Deploy (secrets injected by Cloud Run at runtime, never in the image):
GOOGLE_CLOUD_PROJECT=your-project-id \
GOOGLE_CLOUD_LOCATION=us-central1 \
CORS_ALLOWED_ORIGINS=https://your-service-url.run.app \
./scripts/deploy_cloud_run.sh

# Add --public only for a judged demo (enables unauthenticated access)
./scripts/deploy_cloud_run.sh --public
```

---

## File Map

```
PollMe/
├── README.md
├── LICENSE                           # Apache 2.0
├── docs/                             # Architecture diagram + logo assets
├── requirements.txt
├── Dockerfile                        # Cloud Run container definition
├── .env.example                      # Template — copy to .env, never commit .env
├── .gitignore                        # Ensures .env and .venv are never committed
├── SKILL.md                          # Agent Skill definition for ADK CLI discovery
├── mcp_server.py                     # CandidatePolicyServer (FastMCP, read-only)
├── agents.py                         # All ADK agents + SequentialAgent pipelines
├── security.py                       # Pydantic validation, injection detection, citation check
├── server.py                         # FastAPI REST endpoints
├── run.py                            # App launcher / dependency checker
├── pollme_agent/                     # ADK-discoverable package (adk run / adk web)
│   ├── __init__.py                   # `from . import agent` (ADK discovery convention)
│   └── agent.py                      # Exposes root_agent = quiz_generation_pipeline
├── scripts/
│   ├── run_local.sh                  # Local launch helper (web / run / app modes)
│   └── deploy_cloud_run.sh           # Cloud Run deploy with GCP Secret Manager
└── frontend/
    ├── index.html
    ├── style.css
    └── app.js
```

---

## Rubric Mapping

| Key Concept | Where it's demonstrated |
|---|---|
| **Agent / Multi-agent system (ADK)** | `agents.py` — 5 `Agent` definitions + 2 `SequentialAgent` pipelines (`election_search_pipeline`, `quiz_generation_pipeline`); `pollme_agent/agent.py` exposes `root_agent` |
| **MCP Server** | `mcp_server.py` — `FastMCP` server with 3 read-only tools consumed via `stdio_client` / `StdioServerParameters` in `agents.py::call_mcp_tool()` |
| **Security features** | `security.py` (Pydantic validation, injection detection, citation verification); `.gitignore` + `.env.example` (no leaked secrets); `Dockerfile` (non-root user); `scripts/deploy_cloud_run.sh` (GCP Secret Manager) |
| **Deployability** | `Dockerfile` + `scripts/deploy_cloud_run.sh` — containerized, Cloud Run deploy script with Secret Manager integration |
| **Agent Skills (Agents CLI)** | `SKILL.md` defines the packaged skill; `pollme_agent/` is the ADK-discoverable package; `adk run pollme_agent` / `adk web` / `./scripts/run_local.sh run` are the CLI entry points |

---

## License

Apache 2.0 — see [LICENSE](LICENSE). Copyright 2026 Olivia Chakraborty.
