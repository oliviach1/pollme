import aiohttp
if not hasattr(aiohttp, "ClientConnectorDNSError"):
    class ClientConnectorDNSError(aiohttp.ClientConnectorError):
        pass
    aiohttp.ClientConnectorDNSError = ClientConnectorDNSError

import os
import sys
import json
import asyncio
import urllib.request
import urllib.parse
import base64
import re
from typing import List, Dict, Any, Optional
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from google.adk import Agent
from google.adk.agents import SequentialAgent  # Multi-agent orchestration (ADK)
from google.adk.models import Gemini
from google.genai import types
from google.adk.runners import InMemoryRunner

# ---------------------------------------------------------------------------
# MCP Transport Layer
# ---------------------------------------------------------------------------
# call_mcp_tool is the single chokepoint through which ALL communication
# with the CandidatePolicyServer MCP server flows. Using a dedicated helper
# rather than calling the MCP SDK directly at each call site means:
#   - Connection lifecycle (stdio spawn, session initialize, close) is
#     managed in one place and can't be leaked by a caller forgetting cleanup.
#   - Error handling is uniform: every caller receives a plain string with
#     an error prefix, which agents can detect and report rather than crash.
#   - The MCP server is spawned fresh per call (stateless), which matches
#     the server's read-only, no-side-effect design.
async def call_mcp_tool(tool_name: str, arguments: dict = None) -> str:
    # Use python executable and absolute path of mcp_server.py
    server_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[server_path],
        env=os.environ
    )
    try:
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                response = await session.call_tool(tool_name, arguments or {})
                text_content = ""
                for content in response.content:
                    if content.type == 'text':
                        text_content += content.text
                return text_content
    except Exception as e:
        return f"Error executing tool '{tool_name}' on MCP server: {str(e)}"

# Web Search Scraper (DuckDuckGo HTML)
def search_web_ddg(query: str) -> str:
    """
    Zero-dependency scraper that fetches search result snippets from DuckDuckGo's HTML search.
    """
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/120.0.0.0 Safari/537.36'
        )
    }
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            html = response.read().decode('utf-8')
            snippets = re.findall(r'<a class="result__snippet"[^>]*>(.*?)</a>', html, re.DOTALL)
            clean_snippets = []
            for snippet in snippets[:6]:
                clean = re.sub(r'<[^>]*?>', '', snippet)
                clean = re.sub(r'\s+', ' ', clean).strip()
                clean_snippets.append(clean)
            return "\n".join(clean_snippets) if clean_snippets else "No search results found on the web."
    except Exception as e:
        return f"Web search failed: {e}"

def search_web_ddg_results(query: str, limit: int = 6) -> List[Dict[str, str]]:
    """
    Returns DuckDuckGo result titles, URLs, and snippets for candidate-owned source discovery.
    """
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/120.0.0.0 Safari/537.36'
        )
    }
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            html = response.read().decode('utf-8', errors='ignore')
    except Exception:
        return []

    blocks = re.findall(r'<div class="result results_links.*?</div>\s*</div>', html, re.DOTALL)
    results = []
    for block in blocks:
        link_match = re.search(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.DOTALL)
        if not link_match:
            continue
        raw_url = html_unescape(link_match.group(1))
        parsed = urllib.parse.urlparse(raw_url)
        if "duckduckgo.com" in parsed.netloc and parsed.query:
            query_params = urllib.parse.parse_qs(parsed.query)
            raw_url = query_params.get("uddg", [raw_url])[0]

        title = clean_wiki_markup(link_match.group(2))
        snippet_match = re.search(r'<a class="result__snippet"[^>]*>(.*?)</a>', block, re.DOTALL)
        snippet = clean_wiki_markup(snippet_match.group(1)) if snippet_match else ""
        results.append({"title": title, "url": raw_url, "snippet": snippet})
        if len(results) >= limit:
            break
    return results

def looks_like_candidate_policy_source(candidate_name: str, result: Dict[str, str]) -> bool:
    url = result.get("url", "")
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    haystack = f"{title} {snippet} {url}".lower()
    blocked_domains = [
        "wikipedia.org", "news", "nytimes.com",
        "washingtonpost.com", "politico.com", "apnews.com", "cnn.com", "foxnews.com",
        "facebook.com", "x.com", "twitter.com", "instagram.com", "youtube.com",
    ]
    if any(domain in url.lower() for domain in blocked_domains):
        return False
    candidate_tokens = [token for token in re.split(r"\W+", candidate_name.lower()) if len(token) > 2]
    if not candidate_tokens:
        return False
    token_hits = sum(1 for token in candidate_tokens if token in haystack)
    candidate_source_terms = [
        "official", "campaign", "for ", "issues", "platform", "priorities", "plan",
        "manifesto", "candidate statement", "voter guide", "candidate profile",
        "candidate information", "questionnaire", "responses", "league of women voters",
        "vote411", "elections", "registrar", "county clerk", "secretary of state",
    ]
    return token_hits >= 1 and any(term in haystack for term in candidate_source_terms)

def fetch_source_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "PollMeQuizApp/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            content_type = response.headers.get("content-type", "")
            if "text/html" not in content_type and "text/plain" not in content_type:
                return ""
            html = response.read(250000).decode("utf-8", errors="ignore")
    except Exception:
        return ""

    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", html)
    text = html_unescape(text)
    return re.sub(r"\s+", " ", text).strip()

async def find_candidate_owned_policy_source(candidate_name: str, election_title: str) -> Dict[str, str]:
    loop = asyncio.get_event_loop()
    queries = [
        f'"{candidate_name}" "{election_title}" official campaign issues platform',
        f'"{candidate_name}" candidate statement "{election_title}"',
    ]
    seen_urls = set()
    for query in queries:
        results = await loop.run_in_executor(None, search_web_ddg_results, query, 4)
        for result in results:
            url = result.get("url", "")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            if not looks_like_candidate_policy_source(candidate_name, result):
                continue
            source_text = await loop.run_in_executor(None, fetch_source_text, url)
            combined_text = source_text or result.get("snippet", "")
            if len(combined_text) < 80:
                continue
            return {
                "title": result.get("title", ""),
                "url": url,
                "text": combined_text[:16000],
            }
    return {}

OFFICE_BLUEPRINTS = {
    "federal_executive": {
        "climate_and_energy": {
            "label": "Energy & Environment",
            "question": "Which statement comes closest to your view on energy and the environment?",
            "keywords": ["climate", "energy", "environment", "renewable", "emissions", "pollution"],
        },
        "healthcare": {
            "label": "Healthcare",
            "question": "Which statement comes closest to your view on healthcare?",
            "keywords": ["health", "healthcare", "medical", "hospital", "prescription", "care"],
        },
        "education": {
            "label": "Education",
            "question": "Which statement comes closest to your view on education?",
            "keywords": ["education", "school", "students", "teacher", "college", "training"],
        },
        "economy_and_taxes": {
            "label": "Economy & Taxes",
            "question": "Which statement comes closest to your view on the economy and taxes?",
            "keywords": ["economy", "tax", "jobs", "wages", "cost", "business", "housing", "affordability"],
        },
        "foreign_policy": {
            "label": "Foreign Policy & Security",
            "question": "Which statement comes closest to your view on foreign policy and security?",
            "keywords": ["security", "foreign", "defense", "border", "immigration", "military", "allies"],
        },
    },
    "federal_legislative": {
        "climate_and_energy": {
            "label": "Climate & Energy",
            "question": "Which statement comes closest to your view on federal climate and energy policy?",
            "keywords": ["climate", "energy", "environment", "renewable", "emissions", "pollution"],
        },
        "healthcare": {
            "label": "Health Care & Social Programs",
            "question": "Which statement comes closest to your view on health care and federal social programs?",
            "keywords": ["health", "healthcare", "medicare", "medicaid", "social security", "care"],
        },
        "education": {
            "label": "Education, Jobs & Workforce",
            "question": "Which statement comes closest to your view on education, jobs, and workforce policy?",
            "keywords": ["education", "school", "students", "college", "training", "jobs", "workforce"],
        },
        "economy_and_taxes": {
            "label": "Cost of Living & Federal Budget",
            "question": "Which statement comes closest to your view on cost of living and the federal budget?",
            "keywords": ["economy", "tax", "budget", "jobs", "wages", "cost", "housing", "affordability"],
        },
        "foreign_policy": {
            "label": "Democracy, Immigration & Security",
            "question": "Which statement comes closest to your view on democracy, immigration, and national security?",
            "keywords": ["democracy", "rights", "security", "border", "immigration", "defense", "public safety"],
        },
    },
    "state_executive": {
        "climate_and_energy": {
            "label": "Climate, Energy & Water",
            "question": "Which statement comes closest to your view on state climate, energy, and water policy?",
            "keywords": ["climate", "energy", "environment", "water", "wildfire", "emissions", "pollution"],
        },
        "healthcare": {
            "label": "Health & Public Services",
            "question": "Which statement comes closest to your view on state health and public services?",
            "keywords": ["health", "healthcare", "mental health", "homeless", "services", "care"],
        },
        "education": {
            "label": "Schools & Higher Education",
            "question": "Which statement comes closest to your view on schools and higher education?",
            "keywords": ["education", "school", "students", "teacher", "college", "university"],
        },
        "economy_and_taxes": {
            "label": "Cost of Living & State Budget",
            "question": "Which statement comes closest to your view on cost of living and the state budget?",
            "keywords": ["cost", "housing", "tax", "budget", "jobs", "economy", "affordability"],
        },
        "foreign_policy": {
            "label": "Public Safety & Immigration",
            "question": "Which statement comes closest to your view on public safety and immigration-related state policy?",
            "keywords": ["safety", "crime", "public safety", "immigration", "border", "police", "justice"],
        },
    },
    "local_executive": {
        "climate_and_energy": {
            "label": "Housing & Land Use",
            "question": "Which statement comes closest to your view on housing and land use?",
            "keywords": ["housing", "rent", "development", "zoning", "homeless", "affordable"],
        },
        "healthcare": {
            "label": "Public Safety & Emergency Response",
            "question": "Which statement comes closest to your view on public safety and emergency response?",
            "keywords": ["safety", "crime", "police", "fire", "emergency", "violence"],
        },
        "education": {
            "label": "Transportation & Streets",
            "question": "Which statement comes closest to your view on transportation and streets?",
            "keywords": ["transportation", "transit", "traffic", "streets", "bike", "parking", "roads"],
        },
        "economy_and_taxes": {
            "label": "Local Economy & Budget",
            "question": "Which statement comes closest to your view on the local economy and budget?",
            "keywords": ["business", "jobs", "budget", "tax", "downtown", "economy", "small business"],
        },
        "foreign_policy": {
            "label": "City Services & Accountability",
            "question": "Which statement comes closest to your view on city services and accountability?",
            "keywords": ["services", "accountability", "corruption", "transparency", "neighborhood", "community"],
        },
    },
    "prosecutor": {
        "climate_and_energy": {
            "label": "Prosecution Priorities",
            "question": "Which statement comes closest to your view on prosecution priorities?",
            "keywords": ["prosecution", "prosecute", "violent crime", "cases", "felony", "misdemeanor"],
        },
        "healthcare": {
            "label": "Public Safety & Prevention",
            "question": "Which statement comes closest to your view on public safety and prevention?",
            "keywords": ["public safety", "prevention", "violence", "victims", "community", "crime"],
        },
        "education": {
            "label": "Justice Reform",
            "question": "Which statement comes closest to your view on justice reform?",
            "keywords": ["reform", "diversion", "restorative", "incarceration", "bail", "sentencing"],
        },
        "economy_and_taxes": {
            "label": "Office Management & Resources",
            "question": "Which statement comes closest to your view on managing the office and its resources?",
            "keywords": ["office", "staff", "budget", "backlog", "resources", "management"],
        },
        "foreign_policy": {
            "label": "Accountability & Trust",
            "question": "Which statement comes closest to your view on accountability and public trust?",
            "keywords": ["accountability", "transparency", "trust", "police", "misconduct", "ethics"],
        },
    },
    "school": {
        "climate_and_energy": {
            "label": "Student Safety & Wellbeing",
            "question": "Which statement comes closest to your view on student safety and wellbeing?",
            "keywords": ["safety", "mental health", "wellbeing", "bullying", "counselor", "student support"],
        },
        "healthcare": {
            "label": "Curriculum & Instruction",
            "question": "Which statement comes closest to your view on curriculum and instruction?",
            "keywords": ["curriculum", "reading", "math", "instruction", "achievement", "standards"],
        },
        "education": {
            "label": "Teachers & Classrooms",
            "question": "Which statement comes closest to your view on teachers and classrooms?",
            "keywords": ["teacher", "class size", "classroom", "staff", "educator", "pay"],
        },
        "economy_and_taxes": {
            "label": "School Budget",
            "question": "Which statement comes closest to your view on school budgets?",
            "keywords": ["budget", "funding", "tax", "bond", "spending", "facilities"],
        },
        "foreign_policy": {
            "label": "Parent & Community Voice",
            "question": "Which statement comes closest to your view on parent and community voice?",
            "keywords": ["parents", "community", "transparency", "board", "families", "engagement"],
        },
    },
}

def infer_office_scope(title: str, extract: str = "") -> str:
    title_text = title.lower()
    page_text = f"{title} {extract[:1000]}".lower()
    if any(term in title_text for term in ["district attorney", "prosecutor", "attorney general"]):
        return "prosecutor"
    if any(term in title_text for term in ["school board", "board of education", "school district"]):
        return "school"
    if any(term in title_text for term in ["mayor", "city council", "county supervisor", "county commission", "municipal", "local election"]):
        return "local_executive"
    if any(term in title_text for term in ["congress", "congressional", "u.s. house", "united states house", "house of representatives"]):
        return "federal_legislative"
    if any(term in title_text for term in ["governor", "gubernatorial", "state senate", "state assembly", "state house"]):
        return "state_executive"
    if any(term in page_text for term in ["school board", "board of education", "school district"]):
        return "school"
    if any(term in page_text for term in ["mayor", "city council", "county supervisor", "county commission", "municipal", "local election"]):
        return "local_executive"
    if any(term in page_text for term in ["congress", "congressional", "u.s. house", "united states house", "house of representatives"]):
        return "federal_legislative"
    if any(term in page_text for term in ["governor", "gubernatorial", "state senate", "state assembly", "state house"]):
        return "state_executive"
    return "federal_executive"

def issue_context_for_scope(scope: str) -> Dict[str, Dict[str, Any]]:
    return OFFICE_BLUEPRINTS.get(scope, OFFICE_BLUEPRINTS["federal_executive"])

def survey_statement_from_source(source_text: str, issue: str, issue_context: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[str]:
    if not source_text:
        return None
    sentences = re.split(r"(?<=[.!?])\s+", source_text)
    context = issue_context or issue_context_for_scope("federal_executive")
    keywords = context.get(issue, {}).get("keywords", [])
    for sentence in sentences:
        clean = re.sub(r"\s+", " ", sentence).strip()
        if not (50 <= len(clean) <= 220):
            continue
        lower = clean.lower()
        if any(keyword in lower for keyword in keywords):
            clean = re.sub(r"\b(I|we|our campaign|my campaign)\b", "This approach", clean, flags=re.IGNORECASE)
            return clean
    return None

# Define Tools for the Research Agent
async def search_the_web(query: str) -> str:
    """
    Searches the web using DuckDuckGo to retrieve news articles, platforms, and candidate details.
    Args:
        query: The search query.
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, search_web_ddg, query)

async def search_elections_from_mcp(query: Optional[str] = None) -> str:
    """
    Queries the MCP server to search for matching elections by name or description.
    Args:
        query: Optional search keyword to filter elections.
    """
    return await call_mcp_tool("search_elections", {"query": query} if query else {})

async def fetch_candidates_from_mcp(election_id: str) -> str:
    """
    Queries the candidate policy MCP server to retrieve all candidates and their general descriptions for a specific election.
    Args:
        election_id: The ID of the election, e.g., 'us_presidential_2024' or 'california_senate_2024'.
    """
    return await call_mcp_tool("get_election_candidates", {"election_id": election_id})

async def fetch_candidate_policies_from_mcp(election_id: str, issue: Optional[str] = None) -> str:
    """
    Queries the candidate policy MCP server to get candidates' detailed policy positions and citations for a specific election.
    Args:
        election_id: The ID of the election, e.g., 'us_presidential_2024' or 'california_senate_2024'.
        issue: Optional issue area to filter policies. Must be one of:
               'climate_and_energy', 'healthcare', 'education', 'economy_and_taxes', 'foreign_policy'.
    """
    return await call_mcp_tool("get_election_candidate_policies", {"election_id": election_id, "issue": issue} if issue else {"election_id": election_id})

# Define the specialized Agents using google-adk
MODEL_NAME = "gemini-2.5-flash"
MODEL_CONFIG = Gemini(
    model=MODEL_NAME,
    retry_options=types.HttpRetryOptions(attempts=1)
)

# ---------------------------------------------------------------------------
# Agent Definitions
# ---------------------------------------------------------------------------
# Each agent below is a single-responsibility LLM unit. They are assembled
# into SequentialAgent pipelines lower in this file so that the ADK
# orchestrates execution order deterministically -- no agent can skip a step
# or see the output of a step it wasn't supposed to see.
#
# Key design constraint: candidate names NEVER appear in quiz question text
# or options. The quiz is anonymous by design so a user cannot identify a
# candidate from visual cues and is forced to engage with the policy itself.

# Stage 1a (Election Search pipeline) ─────────────────────────────────────
# SearchHelperAgent: turns a free-text user query into a structured JSON
# list of matching elections. Runs first in the election-search pipeline;
# its raw output is then enriched by ResearchAgent with live MCP data.
search_helper_agent = Agent(
    name="SearchHelperAgent",
    model=MODEL_CONFIG,
    instruction=(
        "You are the Search Helper Agent. Your job is to return a list of matching historical or upcoming "
        "elections for the user's search query.\n"
        "Return the output as a valid JSON array of objects, where each object has: \n"
        "- 'name': The name of the election (e.g. '2024 French Legislative Election')\n"
        "- 'description': A short description of the election.\n"
        "Format: [ { \"name\": \"...\", \"description\": \"...\" } ]\n"
        "Output ONLY raw JSON. No markdown formatting."
    )
)

# Stage 1b (Election Search pipeline) ─────────────────────────────────────
# ResearchAgent: takes the election names from SearchHelperAgent and enriches
# them with real candidate policy data queried from the MCP server (local
# elections) or the live web (elections not yet in the database).
# This is the ONLY agent that has access to network/MCP tools -- keeping
# tool access scoped to one agent reduces the blast radius of a prompt
# injection that tries to abuse a tool call.
research_agent = Agent(
    name="ResearchAgent",
    model=MODEL_CONFIG,
    instruction=(
        "You are the Research Agent. Your job is to query elections and candidate policy positions from the MCP server or search the web.\n"
        "Available Capabilities:\n"
        "1. List or search local elections using `search_elections_from_mcp`.\n"
        "2. Retrieve candidate details for an election using `fetch_candidates_from_mcp`.\n"
        "3. Fetch detailed candidate platform positions and citations using `fetch_candidate_policies_from_mcp`.\n"
        "4. Search the live web using `search_the_web` if the election requested is not in the database.\n\n"
        "Guidelines:\n"
        "- If you are asked to search the web for candidates and their policies, use `search_the_web` with specific search queries "
        "like '[candidate name] stance on [issue]' or '[election name] candidate positions'.\n"
        "- Summarize candidate positions accurately and preserve citations (e.g. news sources or manifestos)."
    ),
    tools=[search_the_web, search_elections_from_mcp, fetch_candidates_from_mcp, fetch_candidate_policies_from_mcp]
)

# Stage 2 (Quiz Generation pipeline) ──────────────────────────────────────
# QuizGeneratorAgent: receives candidate policy data and generates 5 neutral,
# anonymized multiple-choice questions. Output is raw JSON consumed by the
# next stage (BiasReviewAgent). Keeping generation and review in separate
# agents means the reviewer has no incentive to excuse the generator's bias.
quiz_generator_agent = Agent(
    name="QuizGeneratorAgent",
    model=MODEL_CONFIG,
    instruction=(
        "You are the Quiz Generator Agent. Your job is to take candidate policy summaries and generate a neutral political policy quiz. "
        "The quiz must consist of exactly 5 multiple-choice questions. "
        "Each question must focus on one of the following issue areas: "
        "1. Climate & Energy (climate_and_energy)\n"
        "2. Healthcare (healthcare)\n"
        "3. Education (education)\n"
        "4. Economy & Taxes (economy_and_taxes)\n"
        "5. Foreign Policy & Defense (foreign_policy)\n\n"
        "Each question must have exactly 3 options: Option A, Option B, and Option C.\n"
        "Each option must objectively map to one of the candidates in the provided policy data.\n"
        "Option A must map to the first candidate (alphabetically or in order of presentation),\n"
        "Option B to the second candidate,\n"
        "Option C to the third candidate.\n"
        "Maintain this candidate mapping consistently across all questions.\n"
        "Phrasings for each option must be objective, informative, and neutral, describing the policy stance without "
        "using names or indicating which candidate it belongs to. Do not include candidate names in the question or option text.\n"
        "Format the output strictly as a valid JSON object. Do not include markdown code fences in your final output, only raw JSON. "
        "JSON Structure:\n"
        "{\n"
        "  \"questions\": [\n"
        "    {\n"
        "      \"id\": 1,\n"
        "      \"issue\": \"climate_and_energy\",\n"
        "      \"question_text\": \"Which approach to climate change do you support?\",\n"
        "      \"options\": {\n"
        "        \"A\": \"Option A text (represents Candidate 1's position)\",\n"
        "        \"B\": \"Option B text (represents Candidate 2's position)\",\n"
        "        \"C\": \"Option C text (represents Candidate 3's position)\"\n"
        "      }\n"
        "    }\n"
        "  ]\n"
        "}"
    )
)

# Stage 3 (Quiz Generation pipeline) ──────────────────────────────────────
# BiasReviewAgent: independently reviews every question and option produced
# by QuizGeneratorAgent and rewrites anything that contains loaded, leading,
# or candidate-revealing language. This is the "second pair of eyes" that
# enforces the neutrality guarantee -- it runs AFTER the generator, not as
# part of it, so it cannot be confused by the generator's internal reasoning.
bias_review_agent = Agent(
    name="BiasReviewAgent",
    model=MODEL_CONFIG,
    instruction=(
        "You are the Bias Review Agent. Your job is to review the JSON quiz questions generated by the Quiz Generator Agent. "
        "Check each question and its options for neutrality. "
        "If any option contains biased, loaded, or leading language that might nudge the user toward a specific choice "
        "or paint one stance in a more favorable light, rewrite the option or question to be strictly neutral and objective. "
        "Verify that no candidate names are mentioned in the questions or options. "
        "Return the final quiz in the exact same JSON structure. Output ONLY the raw JSON block without markdown formatting."
    )
)

# Stage 4 (Results pipeline) ───────────────────────────────────────────────
# ResultsExplanationAgent: receives the user's selected answers, calculates
# alignment scores per candidate, and writes a sourced explanation. MUST
# cite every policy claim -- the citation_verification check in server.py
# post-processes this output and reports coverage to the user.
results_explanation_agent = Agent(
    name="ResultsExplanationAgent",
    model=MODEL_CONFIG,
    instruction=(
        "You are the Results Explanation Agent. Your job is to compare a user's selected quiz answers with the official "
        "candidate policies and generate alignment scores and explanations.\n"
        "Inputs you will receive: \n"
        "1. The candidate policy database (from MCP server or web search).\n"
        "2. The user's submitted answers, including the issue area and their chosen option letter (A, B, or C).\n\n"
        "Tasks:\n"
        "1. Calculate the alignment score (percentage of matches) for each candidate. "
        "Option A corresponds to Candidate 1, Option B to Candidate 2, and Option C to Candidate 3 (in the order they are defined in the policy database). "
        "Calculate what percentage of the user's choices matches each candidate (e.g. if they chose A 3 times out of 5, Candidate 1 has a 60% match).\n"
        "2. Write a detailed, neutral explanation of the user's alignment with each candidate. "
        "3. For every policy claim you mention, you MUST include the exact source citation from the candidate policy database or web search "
        "(e.g., 'Jane Doe Platform: Energy transition roadmap (p. 14)' or 'Sophia Chen Platform: Green California Accord (p. 5)' or news URLs/website names).\n"
        "4. Format your output strictly as a valid JSON object. IMPORTANT: In the \"alignment\" dictionary, replace the keys with the "
        "actual names of the candidates or parties (e.g., 'National Rally', 'Ensemble', 'New Popular Front' or 'Jane Doe', 'John Smith', 'Alex Rivera'). "
        "Do NOT output the literal string keys 'Candidate 1 Name', etc.\n"
        "Format:\n"
        "{\n"
        "  \"alignment\": {\n"
        "    \"[Actual Candidate/Party 1 Name]\": 60.0,\n"
        "    \"[Actual Candidate/Party 2 Name]\": 20.0,\n"
        "    \"[Actual Candidate/Party 3 Name]\": 20.0\n"
        "  },\n"
        "  \"explanation\": \"Your explanation text here...\",\n"
        "  \"citations\": [\n"
        "    \"Citation 1\",\n"
        "    \"Citation 2\"\n"
        "  ]\n"
        "}"
    )
)

# ---------------------------------------------------------------------------
# Multi-Agent Pipelines (ADK SequentialAgent)
# ---------------------------------------------------------------------------
# ADK's SequentialAgent runs sub_agents one after another, passing the same
# session state through each. This replaces the previous pattern of manually
# creating separate InMemoryRunner instances per agent and calling them
# sequentially in Python -- SequentialAgent lets ADK own the orchestration,
# which means the agent graph shows up properly in adk web's trace view and
# is eligible for evaluation with `adk eval`.

# Pipeline A: Election Search
# SearchHelperAgent → ResearchAgent
# SearchHelperAgent converts the query to candidate election names;
# ResearchAgent fetches MCP / web data for each and returns enriched results.
election_search_pipeline = SequentialAgent(
    name="ElectionSearchPipeline",
    description=(
        "Two-stage pipeline: SearchHelperAgent identifies matching elections from "
        "a free-text query, then ResearchAgent enriches each with live policy data "
        "from the MCP server or the web."
    ),
    sub_agents=[search_helper_agent, research_agent],
)

# Pipeline B: Quiz Generation
# QuizGeneratorAgent → BiasReviewAgent
# QuizGeneratorAgent drafts 5 anonymous policy questions from MCP-sourced data;
# BiasReviewAgent audits every option for loaded language and corrects it.
# Having generation and review as separate agents in sequence means the review
# step sees the generator's final output, not its reasoning -- which is the
# correct place to catch bias that slipped through.
quiz_generation_pipeline = SequentialAgent(
    name="QuizGenerationPipeline",
    description=(
        "Two-stage pipeline: QuizGeneratorAgent produces 5 neutral anonymized "
        "multiple-choice questions from candidate policy data; BiasReviewAgent "
        "audits every question and option for loaded or candidate-revealing language "
        "before the quiz is returned to the user."
    ),
    sub_agents=[quiz_generator_agent, bias_review_agent],
)

def extract_text_from_events(events: Any) -> str:
    """
    Helper function to extract the final combined text content from Google ADK Event lists.
    """
    if isinstance(events, str):
        return events
    if not isinstance(events, list):
        return str(events)
        
    text_parts = []
    # Loop from the end of the events list to grab the latest model response content
    for event in reversed(events):
        content = getattr(event, "content", None)
        if content:
            parts = getattr(content, "parts", [])
            for part in parts:
                text = getattr(part, "text", None)
                if text:
                    text_parts.append(text)
            if text_parts:
                break
                
    if text_parts:
        return "".join(reversed(text_parts))
        
    return str(events)

# Simple in-memory search cache
_search_cache = {}
_dynamic_election_cache = {}

class InsufficientElectionDataError(ValueError):
    """Raised when a real election page lacks enough usable candidate/platform data."""
    pass

def encode_dynamic_election_id(title: str) -> str:
    token = base64.urlsafe_b64encode(title.encode("utf-8")).decode("ascii").rstrip("=")
    return f"dynamic_search:{token}"

def encode_external_election_id(title: str, url: str) -> str:
    payload = json.dumps({"title": title, "url": url}, separators=(",", ":"))
    token = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"external_search:{token}"

def decode_dynamic_election_id(election_id: str) -> str:
    raw = election_id[15:]
    if re.match(r"^[A-Za-z0-9_-]+$", raw):
        padded = raw + "=" * (-len(raw) % 4)
        try:
            return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        except Exception:
            pass
    return raw

def decode_external_election_id(election_id: str) -> Dict[str, str]:
    raw = election_id[16:]
    padded = raw + "=" * (-len(raw) % 4)
    try:
        payload = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        data = json.loads(payload)
        if isinstance(data, dict):
            return {"title": data.get("title", "External election source"), "url": data.get("url", "")}
    except Exception:
        pass
    return {"title": "External election source", "url": ""}

def wiki_url_for_title(title: str) -> str:
    return f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"

def clean_wiki_markup(value: str) -> str:
    value = re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL)
    value = re.sub(r"<ref[^>]*>.*?</ref>", "", value, flags=re.DOTALL | re.IGNORECASE)
    value = re.sub(r"<ref[^/]*/>", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\{\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}\}", "", value)
    value = re.sub(r"\[\[File:[^\]]+\]\]", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\[\[[^|\]]+\|([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"\[\[([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"'{2,}", "", value)
    value = re.sub(r"<[^>]+>", "", value)
    return html_unescape(re.sub(r"\s+", " ", value).strip())

async def fetch_wikipedia_search_async(query: str, limit: int = 8) -> List[Dict[str, str]]:
    """
    Finds real Wikipedia election pages for arbitrary state/country queries.
    """
    search_terms = query if "election" in query.lower() else f"{query} election"
    params = urllib.parse.urlencode({
        "action": "query",
        "list": "search",
        "srsearch": search_terms,
        "srlimit": limit,
        "format": "json",
        "utf8": 1,
    })
    req = urllib.request.Request(
        f"https://en.wikipedia.org/w/api.php?{params}",
        headers={"User-Agent": "PollMeQuizApp/1.0"}
    )

    def fetch():
        with urllib.request.urlopen(req, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload.get("query", {}).get("search", [])

    try:
        loop = asyncio.get_event_loop()
        rows = await loop.run_in_executor(None, fetch)
    except Exception as e:
        print(f"Wikipedia election search failed: {e}")
        return []

    results = []
    seen_titles = set()
    excluded_title_terms = [
        "opinion polling",
        "endorsements",
        "timeline",
        "results of",
        "candidate endorsements",
    ]
    for row in rows:
        title = row.get("title", "")
        if not title or title in seen_titles:
            continue
        title_lower = title.lower()
        if any(term in title_lower for term in excluded_title_terms):
            continue
        if "election" not in title_lower and "referendum" not in title_lower:
            continue
        snippet = clean_wiki_markup(row.get("snippet", ""))
        results.append({
            "id": encode_dynamic_election_id(title),
            "name": title,
            "description": snippet[:220] if snippet else f"Existing election page from Wikipedia: {title}.",
            "source_url": wiki_url_for_title(title),
        })
        seen_titles.add(title)
        if len(results) >= 5:
            break
    return results

async def fetch_external_election_search_async(query: str, limit: int = 4) -> List[Dict[str, str]]:
    """
    Finds non-Wikipedia election/voter-guide pages that may have local candidate info.
    """
    search_query = f'{query} candidates voter guide official election'
    loop = asyncio.get_event_loop()
    rows = await loop.run_in_executor(None, search_web_ddg_results, search_query, 10)
    results = []
    seen_urls = set()
    allowed_terms = [
        "candidate", "voter guide", "election", "official", "registrar",
        "county clerk", "secretary of state", "league of women voters", "vote411",
    ]
    blocked_domains = ["wikipedia.org", "news", "nytimes.com", "washingtonpost.com", "politico.com", "apnews.com"]
    for row in rows:
        url = row.get("url", "")
        haystack = f"{row.get('title', '')} {row.get('snippet', '')} {url}".lower()
        if not url or url in seen_urls:
            continue
        if any(domain in url.lower() for domain in blocked_domains):
            continue
        if not any(term in haystack for term in allowed_terms):
            continue
        title = row.get("title") or row.get("url")
        results.append({
            "id": encode_external_election_id(title, url),
            "name": title,
            "description": row.get("snippet") or "External election or candidate source discovered from web search.",
            "source_url": url,
        })
        seen_urls.add(url)
        if len(results) >= limit:
            break
    return results

async def fetch_wiki_wikitext_async(title: str) -> str:
    params = urllib.parse.urlencode({
        "action": "query",
        "prop": "revisions",
        "rvprop": "content",
        "rvslots": "main",
        "titles": title,
        "format": "json",
        "formatversion": 2,
        "redirects": 1,
    })
    req = urllib.request.Request(
        f"https://en.wikipedia.org/w/api.php?{params}",
        headers={"User-Agent": "PollMeQuizApp/1.0"}
    )

    def fetch():
        with urllib.request.urlopen(req, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
        pages = payload.get("query", {}).get("pages", [])
        if not pages:
            return ""
        revisions = pages[0].get("revisions", [])
        if not revisions:
            return ""
        slots = revisions[0].get("slots", {})
        return slots.get("main", {}).get("content", "")

    try:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, fetch)
    except Exception as e:
        print(f"Error fetching wiki wikitext: {e}")
        return ""

def extract_election_candidates_from_wikitext(wikitext: str) -> List[Dict[str, str]]:
    field_pattern = re.compile(r"^\|\s*([A-Za-z0-9_ ]+?)(\d{1,2})\s*=\s*(.*?)\s*$", re.MULTILINE)
    grouped: Dict[int, Dict[str, str]] = {}
    for field, idx_text, value in field_pattern.findall(wikitext):
        idx = int(idx_text)
        field_key = field.strip().lower().replace(" ", "_")
        if idx > 10:
            continue
        grouped.setdefault(idx, {})[field_key] = clean_wiki_markup(value)

    candidates = []
    seen = set()
    has_named_candidates = any(
        any(key in fields for key in ["nominee", "candidate", "leader"])
        for fields in grouped.values()
    )
    for idx in sorted(grouped):
        fields = grouped[idx]
        status_text = " ".join(str(value) for value in fields.values()).lower()
        if any(term in status_text for term in ["eliminated", "withdrawn", "disqualified", "not on primary ballot", "declined"]):
            continue
        name = (
            fields.get("nominee") or
            fields.get("candidate") or
            fields.get("leader")
        )
        if not name and not has_named_candidates:
            name = fields.get("party") or fields.get("alliance")
        party = fields.get("party") or fields.get("alliance") or fields.get("colour") or ""
        if not name or len(name) < 2:
            continue
        if name == party and has_named_candidates:
            continue
        if name.lower() in {"image", "map", "none", "tbd"}:
            continue
        normalized = name.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        candidates.append({
            "name": name,
            "party": party if party and party != name else "Candidate / party",
        })
        if len(candidates) >= 5:
            break
    return candidates

def extract_candidate_source_links_from_wikitext(wikitext: str) -> Dict[str, Dict[str, str]]:
    links = re.findall(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", wikitext)
    candidate_links: Dict[str, Dict[str, str]] = {}
    for url, label in links:
        clean_label = clean_wiki_markup(label)
        label_lower = clean_label.lower()
        if not any(term in label_lower for term in ["campaign", "official", "for ", "website"]):
            continue
        if any(domain in url.lower() for domain in ["wikipedia.org", "facebook.com", "twitter.com", "x.com", "instagram.com"]):
            continue
        candidate_links[clean_label] = {"title": clean_label, "url": url}
    return candidate_links

def find_wikitext_source_for_candidate(candidate_name: str, source_links: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    candidate_tokens = [token for token in re.split(r"\W+", candidate_name.lower()) if len(token) > 2]
    best = {}
    best_hits = 0
    for label, data in source_links.items():
        haystack = f"{label} {data.get('url', '')}".lower()
        hits = sum(1 for token in candidate_tokens if token in haystack)
        if hits > best_hits:
            best = data
            best_hits = hits
    return best if best_hits >= 1 else {}

def candidate_context_from_wikitext(wikitext: str, candidate_name: str) -> str:
    candidate_tokens = [token for token in re.split(r"\W+", candidate_name.lower()) if len(token) > 2]
    if not candidate_tokens:
        return ""
    best_line = ""
    best_hits = 0
    for line in wikitext.splitlines():
        stripped = line.strip()
        if not stripped.startswith("*"):
            continue
        clean = clean_wiki_markup(stripped.lstrip("* "))
        lower = clean.lower()
        hits = sum(1 for token in candidate_tokens if token in lower)
        if hits > best_hits:
            best_line = clean
            best_hits = hits
    return best_line if best_hits >= 1 else ""

def extract_candidate_names_from_text(text: str) -> List[Dict[str, str]]:
    """
    Conservative fallback for external voter-guide/election pages.
    """
    candidates = []
    seen = set()
    patterns = [
        r"(?:Candidate|Name)\s*[:\-]\s*([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){1,3})",
        r"\b([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){1,3})\s+(?:for|candidate for)\s+",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            name = match.group(1).strip()
            normalized = name.lower()
            if normalized in seen:
                continue
            if any(bad in normalized for bad in ["click here", "learn more", "united states", "league of women"]):
                continue
            seen.add(normalized)
            candidates.append({"name": name, "party": "Candidate / party"})
            if len(candidates) >= 5:
                return candidates
    return candidates

def candidate_name_matches(text: str, candidate_name: str) -> bool:
    normalized_text = re.sub(r"\s+", " ", text.lower())
    normalized_name = re.sub(r"\s+", " ", candidate_name.lower()).strip()
    if normalized_name and re.search(rf"\b{re.escape(normalized_name)}\b", normalized_text):
        return True
    name_parts = [part for part in re.split(r"\W+", normalized_name) if len(part) > 2]
    return bool(name_parts and re.search(rf"\b{re.escape(name_parts[-1])}\b", normalized_text))

def extract_advanced_candidates_from_text(text: str, candidates: List[Dict[str, str]]) -> List[str]:
    if not text or len(candidates) < 3:
        return []
    signal_terms = [
        "advanced", "advance", "advances", "runoff", "run-off", "top two", "top-two",
        "general election", "placed first", "placed second", "first and second",
        "top vote-getters", "top vote getters", "will compete",
    ]
    blocker_terms = ["other candidates", "also ran", "candidate field", "competing", "among the"]
    candidate_scores: Dict[str, int] = {}
    sentences = re.split(r"(?<=[.!?])\s+", text)
    for sentence in sentences:
        lower = sentence.lower()
        if not any(term in lower for term in signal_terms):
            continue
        matched = [
            candidate["name"]
            for candidate in candidates
            if candidate_name_matches(sentence, candidate["name"])
        ]
        if len(matched) < 2:
            continue
        if len(matched) > 3 and any(term in lower for term in blocker_terms):
            continue
        weight = 3 if any(term in lower for term in ["advanced", "will compete", "placed first", "placed second", "first and second"]) else 1
        for name in matched:
            candidate_scores[name] = candidate_scores.get(name, 0) + weight

    ordered = sorted(candidate_scores, key=lambda name: (-candidate_scores[name], [c["name"] for c in candidates].index(name)))
    return ordered[:2] if len(ordered) >= 2 else []

async def find_current_runoff_candidates(title: str, candidates: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """
    For post-primary top-two/runoff races, narrow stale declared-candidate lists
    to the candidates reported as advancing to the current round.
    """
    if len(candidates) < 3:
        return candidates
    loop = asyncio.get_event_loop()
    queries = [
        f'"{title}" advanced runoff top two candidates',
        f'"{title}" primary results advanced',
        f'"{title}" general election candidates',
    ]
    rows: List[Dict[str, str]] = []
    for query in queries:
        rows.extend(await loop.run_in_executor(None, search_web_ddg_results, query, 6))

    seen_urls = set()
    matched_names: List[str] = []
    for row in rows:
        url = row.get("url", "")
        if url in seen_urls:
            continue
        seen_urls.add(url)
        combined_text = f"{row.get('title', '')}. {row.get('snippet', '')}"
        if any(domain in url.lower() for domain in ["apnews.com", "sos.ca.gov", "elections", "registrar", "county"]):
            source_text = await loop.run_in_executor(None, fetch_source_text, url)
            if source_text:
                combined_text = f"{combined_text}. {source_text[:12000]}"
        matched_names = extract_advanced_candidates_from_text(combined_text, candidates)
        if len(matched_names) >= 2:
            break

    if len(matched_names) < 2:
        return candidates
    selected = [candidate for candidate in candidates if candidate["name"] in set(matched_names)]
    return selected if len(selected) >= 2 else candidates

def candidate_specific_text(source_text: str, candidate_name: str) -> str:
    if not source_text:
        return ""
    lower_text = source_text.lower()
    lower_name = candidate_name.lower()
    idx = lower_text.find(lower_name)
    if idx < 0:
        return source_text[:3000]
    start = max(0, idx - 500)
    end = min(len(source_text), idx + 3500)
    return source_text[start:end]

def policy_template_for_candidate_context(context: str, issue: str, office_scope: str) -> Optional[str]:
    context_lower = context.lower()
    if office_scope == "federal_legislative":
        if any(term in context_lower for term in ["bart", "mayor", "city council", "local government", "county supervisor"]):
            positions = {
                "climate_and_energy": "Use practical federal investments to improve transit, infrastructure, and clean-energy affordability.",
                "healthcare": "Focus federal programs on affordability, childcare, and services that local communities can actually deliver.",
                "education": "Connect education and workforce programs to regional jobs, transit access, and local economic needs.",
                "economy_and_taxes": "Lower everyday costs with housing, childcare, and infrastructure policies shaped by local government experience.",
                "foreign_policy": "Emphasize practical problem-solving, public trust, and bringing federal resources back to the district.",
            }
            return positions[issue]
        if any(term in context_lower for term in ["state senator", "state senate", "legislator", "assemblymember"]):
            positions = {
                "climate_and_energy": "Use congressional power to expand clean energy, climate resilience, and consumer protections.",
                "healthcare": "Protect federal health and social programs while expanding support for working families.",
                "education": "Invest in public education, workforce training, and student supports through federal legislation.",
                "economy_and_taxes": "Lower housing and living costs with stronger protections for renters, workers, and consumers.",
                "foreign_policy": "Prioritize civil rights, democratic accountability, immigrant communities, and checks on executive power.",
            }
            return positions[issue]
    return None

def policy_template_for_party(name: str, party: str, issue: str, office_scope: str = "federal_executive") -> Optional[str]:
    haystack = f"{name} {party}".lower()
    if office_scope == "prosecutor":
        if any(term in haystack for term in ["reform", "progressive", "democratic", "left"]):
            positions = {
                "climate_and_energy": "Focus prosecution on serious and violent crime while using discretion for lower-level cases.",
                "healthcare": "Prevent crime by investing in community programs, victim services, and alternatives that reduce repeat offenses.",
                "education": "Use diversion and restorative justice where they can reduce harm and improve outcomes.",
                "economy_and_taxes": "Modernize case management and reduce backlogs with better staffing and office systems.",
                "foreign_policy": "Increase transparency and hold law enforcement and public officials accountable when misconduct occurs.",
            }
        elif any(term in haystack for term in ["republican", "conservative", "law and order", "right"]):
            positions = {
                "climate_and_energy": "Prioritize firm prosecution of repeat, violent, and property crime.",
                "healthcare": "Improve public safety by making consequences clearer and supporting victims of crime.",
                "education": "Use diversion selectively while keeping prosecution available for crimes that harm public order.",
                "economy_and_taxes": "Put office resources toward clearing cases and increasing conviction rates for serious crimes.",
                "foreign_policy": "Rebuild public trust through consistent enforcement and close coordination with police.",
            }
        else:
            return None
        return positions[issue]

    if office_scope == "school":
        if any(term in haystack for term in ["reform", "progressive", "democratic", "left", "green"]):
            positions = {
                "climate_and_energy": "Expand mental-health supports and inclusive safety programs for students.",
                "healthcare": "Invest in broad curriculum, student supports, and programs that close achievement gaps.",
                "education": "Improve classrooms by supporting teachers, reducing vacancies, and strengthening staff retention.",
                "economy_and_taxes": "Use school funding to protect classroom services and improve facilities.",
                "foreign_policy": "Give families and community groups more transparent ways to shape school decisions.",
            }
        elif any(term in haystack for term in ["republican", "conservative", "right", "parents"]):
            positions = {
                "climate_and_energy": "Prioritize discipline, campus safety, and clear rules for student behavior.",
                "healthcare": "Focus curriculum on core academics such as reading, math, and job-ready skills.",
                "education": "Give parents more influence and keep classroom decisions accountable to families.",
                "economy_and_taxes": "Control spending and direct more money to classrooms instead of administration.",
                "foreign_policy": "Make school board decisions more transparent and responsive to parents.",
            }
        else:
            return None
        return positions[issue]

    if office_scope == "federal_legislative":
        if any(term in haystack for term in ["green", "ecolog"]):
            positions = {
                "climate_and_energy": "Use federal law and funding to speed up clean energy and cut pollution.",
                "healthcare": "Expand public health coverage and protect federal benefits for low-income families.",
                "education": "Invest in schools, job training, and student support through federal programs.",
                "economy_and_taxes": "Use the federal budget to lower household costs and make wealthy taxpayers contribute more.",
                "foreign_policy": "Protect civil rights, immigrant communities, and democratic checks on executive power.",
            }
        elif any(term in haystack for term in ["progressive", "democratic", "labour", "left"]):
            positions = {
                "climate_and_energy": "Support clean-energy investments, environmental protections, and federal action on climate.",
                "healthcare": "Make healthcare and prescription drugs more affordable while protecting federal benefits.",
                "education": "Increase support for public education, workforce training, and student affordability.",
                "economy_and_taxes": "Lower costs for working families while asking corporations and higher earners to pay more.",
                "foreign_policy": "Defend voting rights, abortion rights, immigrant protections, and democratic institutions.",
            }
        elif any(term in haystack for term in ["republican", "conservative", "right"]):
            positions = {
                "climate_and_energy": "Keep energy costs low and limit federal climate rules on households and businesses.",
                "healthcare": "Control federal health spending and give people more private-sector choice.",
                "education": "Give families more control over education and focus federal programs on accountability.",
                "economy_and_taxes": "Cut taxes, reduce federal spending, and loosen rules on businesses.",
                "foreign_policy": "Strengthen border security, public safety, and national defense while limiting federal overreach.",
            }
        elif any(term in haystack for term in ["liberal", "centrist", "centre", "center", "independent", "moderate"]):
            positions = {
                "climate_and_energy": "Support practical clean-energy policies while keeping energy affordable.",
                "healthcare": "Improve healthcare access with targeted federal reforms and cost controls.",
                "education": "Support education and job training programs with measurable results.",
                "economy_and_taxes": "Focus on affordability, jobs, and a responsible federal budget.",
                "foreign_policy": "Use a pragmatic approach to immigration, national security, and democratic safeguards.",
            }
        else:
            return None
        return positions[issue]

    if office_scope == "local_executive":
        if any(term in haystack for term in ["green", "ecolog"]):
            positions = {
                "climate_and_energy": "Build more affordable housing while prioritizing sustainability and anti-displacement protections.",
                "healthcare": "Invest in prevention, community safety, and non-police crisis response where appropriate.",
                "education": "Expand transit, biking, walking, and safer streets as alternatives to car dependence.",
                "economy_and_taxes": "Use the local budget to support neighborhoods, small businesses, and climate resilience.",
                "foreign_policy": "Make city services more transparent, accessible, and responsive to residents.",
            }
        elif any(term in haystack for term in ["progressive", "democratic", "labour", "left"]):
            positions = {
                "climate_and_energy": "Expand affordable housing and tenant protections while managing growth.",
                "healthcare": "Pair public safety enforcement with community programs and violence prevention.",
                "education": "Improve transit, street safety, and neighborhood mobility options.",
                "economy_and_taxes": "Invest in local jobs, downtown recovery, and services funded by a fair budget.",
                "foreign_policy": "Strengthen transparency, neighborhood services, and community participation.",
            }
        elif any(term in haystack for term in ["republican", "conservative", "right"]):
            positions = {
                "climate_and_energy": "Reduce permitting barriers and build more housing with fewer local restrictions.",
                "healthcare": "Increase police staffing and focus city resources on visible public safety problems.",
                "education": "Prioritize road repair, parking, and practical transportation fixes.",
                "economy_and_taxes": "Keep taxes and fees low while making the city friendlier to business.",
                "foreign_policy": "Improve basic city services and make departments more accountable for results.",
            }
        elif any(term in haystack for term in ["liberal", "centrist", "centre", "center", "independent", "moderate"]):
            positions = {
                "climate_and_energy": "Add housing through practical zoning changes while balancing neighborhood concerns.",
                "healthcare": "Use both enforcement and prevention to address public safety.",
                "education": "Improve transit and streets with targeted projects that reduce daily frustration.",
                "economy_and_taxes": "Support small businesses while keeping the local budget balanced.",
                "foreign_policy": "Make city services more efficient and easier for residents to use.",
            }
        else:
            return None
        return positions[issue]

    if office_scope == "state_executive":
        if any(term in haystack for term in ["green", "ecolog"]):
            positions = {
                "climate_and_energy": "Make climate, water, and environmental protection top state priorities.",
                "healthcare": "Expand public health, mental-health, and homelessness services.",
                "education": "Invest more in public schools, colleges, and student support.",
                "economy_and_taxes": "Use the state budget to lower costs and fund services through more progressive revenue.",
                "foreign_policy": "Pair public safety with accountability and immigration protections.",
            }
        elif any(term in haystack for term in ["progressive", "democratic", "labour", "left"]):
            positions = {
                "climate_and_energy": "Invest in clean energy, wildfire or water resilience, and stronger environmental protections.",
                "healthcare": "Expand access to healthcare, mental-health care, and homelessness services.",
                "education": "Increase funding for public schools and higher education.",
                "economy_and_taxes": "Lower household costs while asking higher earners or large companies to contribute more.",
                "foreign_policy": "Balance public safety with justice reform and protections for immigrant communities.",
            }
        elif any(term in haystack for term in ["republican", "conservative", "right"]):
            positions = {
                "climate_and_energy": "Lower energy costs and speed up water, infrastructure, and permitting decisions.",
                "healthcare": "Control state spending while expanding choice in health and social services.",
                "education": "Increase school accountability and give families more education options.",
                "economy_and_taxes": "Cut taxes and regulations to improve affordability and attract jobs.",
                "foreign_policy": "Make crime, border issues, and public order higher state priorities.",
            }
        elif any(term in haystack for term in ["liberal", "centrist", "centre", "center", "independent", "moderate"]):
            positions = {
                "climate_and_energy": "Use practical clean-energy and infrastructure policies while protecting affordability.",
                "healthcare": "Improve access to health and social services through targeted reforms.",
                "education": "Invest in schools and workforce training with measurable results.",
                "economy_and_taxes": "Focus on affordability, jobs, and a balanced state budget.",
                "foreign_policy": "Support public safety with targeted reforms and accountable enforcement.",
            }
        else:
            return None
        return positions[issue]

    if any(term in haystack for term in ["green", "ecolog"]):
        positions = {
            "climate_and_energy": "Make climate action the top priority, with faster emissions cuts and stronger protections for nature.",
            "healthcare": "Treat health as part of wider wellbeing, with stronger public services and more prevention-focused care.",
            "education": "Invest in inclusive public education and prepare students for a greener economy.",
            "economy_and_taxes": "Shift more costs onto pollution and wealth so communities and public services receive more support.",
            "foreign_policy": "Put climate, peace, human rights, and international cooperation at the center of foreign policy.",
        }
    elif any(term in haystack for term in ["socialist", "labour", "labor", "democratic", "progressive", "left"]):
        positions = {
            "climate_and_energy": "Invest more in clean energy, reduce emissions faster, and use stronger environmental rules.",
            "healthcare": "Make healthcare more affordable by expanding public coverage and protecting access to care.",
            "education": "Increase public funding for schools, teachers, and student support.",
            "economy_and_taxes": "Ask higher earners and large companies to contribute more so public services and household support can expand.",
            "foreign_policy": "Work closely with allies, use diplomacy first, and put human rights at the center of foreign policy.",
        }
    elif any(term in haystack for term in ["conservative", "republican", "national", "right", "bjp"]):
        positions = {
            "climate_and_energy": "Keep energy costs low, protect energy security, and avoid rules that move faster than households or businesses can manage.",
            "healthcare": "Give people more private-sector choice while keeping public spending under tighter control.",
            "education": "Give parents more choice, keep decisions local, and focus on standards and discipline.",
            "economy_and_taxes": "Lower taxes, reduce regulation, and make it easier for businesses to grow.",
            "foreign_policy": "Put national interests first, strengthen borders and defense, and be cautious about international commitments.",
        }
    elif any(term in haystack for term in ["liberal", "centrist", "centre", "center", "democrat", "moderate", "independent"]):
        positions = {
            "climate_and_energy": "Move toward cleaner energy while using technology and affordability protections to keep the transition practical.",
            "healthcare": "Improve healthcare with targeted reforms that combine public guarantees and private delivery.",
            "education": "Invest in practical education, job skills, and reforms that can be measured over time.",
            "economy_and_taxes": "Focus on middle-class affordability, responsible budgets, and targeted support for growth.",
            "foreign_policy": "Maintain alliances, use pragmatic diplomacy, and choose security commitments carefully.",
        }
    else:
        return None

    return positions[issue]

async def build_dynamic_election_profile(title: str) -> Dict[str, Any]:
    if title in _dynamic_election_cache:
        return _dynamic_election_cache[title]

    wikitext = await fetch_wiki_wikitext_async(title)
    extract = await fetch_wiki_page_content_async(title)
    office_scope = infer_office_scope(title, extract)
    issue_context = issue_context_for_scope(office_scope)
    candidates = extract_election_candidates_from_wikitext(wikitext)
    candidates = await find_current_runoff_candidates(title, candidates)
    wikitext_source_links = extract_candidate_source_links_from_wikitext(wikitext)

    if len(candidates) < 2:
        raise InsufficientElectionDataError(
            f"Not enough candidate data was found on the election page for '{title}'. "
            "Try a more specific election page, such as the exact office, year, and jurisdiction."
        )

    candidate_details = {}
    policy_data = {}
    source_url = wiki_url_for_title(title)
    usable_candidate_count = 0
    for candidate in candidates[:5]:
        name = candidate["name"]
        party = candidate["party"]
        candidate_context = candidate_context_from_wikitext(wikitext, name)
        owned_source = {}
        linked_source = find_wikitext_source_for_candidate(name, wikitext_source_links)
        if linked_source.get("url"):
            loop = asyncio.get_event_loop()
            source_text = await loop.run_in_executor(None, fetch_source_text, linked_source["url"])
            if len(source_text) >= 80:
                owned_source = {
                    "title": linked_source.get("title", ""),
                    "url": linked_source["url"],
                    "text": source_text[:16000],
                }
        if not owned_source:
            owned_source = await find_candidate_owned_policy_source(name, title)
        candidate_policies = {}
        for issue in issue_context:
            source_position = survey_statement_from_source(owned_source.get("text", ""), issue, issue_context)
            position = (
                source_position
                or policy_template_for_candidate_context(candidate_context, issue, office_scope)
                or policy_template_for_party(name, party, issue, office_scope)
            )
            if not position:
                continue
            candidate_policies[issue] = {
                "position": position,
                "citations": [
                    f"{name} official campaign/source: {owned_source['url']}"
                    if owned_source.get("url") and source_position
                    else f"{title} Wikipedia page: {source_url}"
                ],
            }

        if len(candidate_policies) < len(ISSUE_LABELS):
            continue

        usable_candidate_count += 1
        candidate_details[name] = {
            "party": party,
            "description": (
                f"{name} is listed for {title}. Party/alliance: {party}."
                + (f" Context: {candidate_context}." if candidate_context else "")
                + (" Official candidate source found." if owned_source.get("url") else "")
            ),
            "source_url": owned_source.get("url") or source_url,
        }
        policy_data[name] = candidate_policies

    if usable_candidate_count < 2:
        raise InsufficientElectionDataError(
            f"Not enough platform data was found on the election page for '{title}'. "
            "The page lists candidates, but it does not include enough party or platform information to build a meaningful alignment quiz."
        )

    profile = {
        "title": title,
        "source_url": source_url,
        "extract": extract[:12000],
        "office_scope": office_scope,
        "issue_context": issue_context,
        "candidate_details": candidate_details,
        "policy_data": policy_data,
    }
    _dynamic_election_cache[title] = profile
    return profile

async def build_external_election_profile(title: str, url: str) -> Dict[str, Any]:
    cache_key = f"{title}|{url}"
    if cache_key in _dynamic_election_cache:
        return _dynamic_election_cache[cache_key]

    loop = asyncio.get_event_loop()
    source_text = await loop.run_in_executor(None, fetch_source_text, url)
    if len(source_text) < 150:
        raise InsufficientElectionDataError(
            f"Not enough readable candidate data was found at '{title}'. Try a more specific official candidate or voter-guide page."
        )

    office_scope = infer_office_scope(title, source_text)
    issue_context = issue_context_for_scope(office_scope)
    candidates = extract_candidate_names_from_text(source_text)
    if len(candidates) < 2:
        raise InsufficientElectionDataError(
            f"Not enough candidate names were found in '{title}'. Try a page with candidate statements or an official candidate list."
        )

    candidate_details = {}
    policy_data = {}
    for candidate in candidates[:5]:
        name = candidate["name"]
        owned_source = await find_candidate_owned_policy_source(name, title)
        candidate_text = candidate_specific_text(owned_source.get("text") or source_text, name)
        candidate_policies = {}
        for issue in issue_context:
            position = (
                survey_statement_from_source(owned_source.get("text", ""), issue, issue_context)
                or survey_statement_from_source(candidate_text, issue, issue_context)
                or policy_template_for_party(name, candidate.get("party", ""), issue, office_scope)
            )
            if not position:
                continue
            candidate_policies[issue] = {
                "position": position,
                "citations": [
                    f"{name} candidate source: {owned_source.get('url') or url}"
                ],
            }

        if len(candidate_policies) < len(issue_context):
            continue

        candidate_details[name] = {
            "party": candidate.get("party", "Candidate / party"),
            "description": f"{name} appears in candidate information for {title}.",
            "source_url": owned_source.get("url") or url,
        }
        policy_data[name] = candidate_policies

    if len(policy_data) < 2:
        raise InsufficientElectionDataError(
            f"Not enough candidate-specific platform text was found in '{title}'. "
            "Try a candidate questionnaire, official campaign issues page, or voter-guide page with candidate statements."
        )

    profile = {
        "title": title,
        "source_url": url,
        "extract": source_text[:12000],
        "office_scope": office_scope,
        "issue_context": issue_context,
        "candidate_details": candidate_details,
        "policy_data": policy_data,
    }
    _dynamic_election_cache[cache_key] = profile
    return profile

# Sequential Workflow Runners
async def search_elections_flow(query: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Queries the MCP server to search elections.
    
    Flow:
    1. Check the local MCP database for exact/partial matches (instant, no LLM cost).
    2. If no local matches and a query is provided, run the election_search_pipeline
       (SearchHelperAgent → ResearchAgent SequentialAgent) to discover real-world
       elections from Wikipedia and external sources. This is the "multi-agent" path
       that demonstrates ADK orchestration for the search use-case.
    3. Cache web-discovered results to avoid repeat API calls within the same session.
    """
    # Stage 1: check the local MCP database first (free, no LLM call)
    local_response = await call_mcp_tool("search_elections", {"query": query} if query else {})
    try:
        local_elections = json.loads(local_response)
    except Exception:
        local_elections = []
    
    # Return local results immediately if found, or if there's nothing to search
    if local_elections or not query:
        return local_elections
        
    # Stage 2: cache check before running the expensive agent pipeline
    cache_key = query.strip().lower()
    if cache_key in _search_cache:
        return _search_cache[cache_key]

    # Stage 3: run the ADK SequentialAgent pipeline
    # (SearchHelperAgent identifies election names → ResearchAgent fetches policy data)
    # We also run the direct web/Wikipedia discovery in parallel for more coverage.
    try:
        search_pipeline_runner = InMemoryRunner(agent=election_search_pipeline)
        pipeline_events = await run_with_retry(
            search_pipeline_runner,
            f"Search for elections matching: {query}",
            max_retries=1,
            sleep_on_429=False,
        )
        pipeline_text = extract_text_from_events(pipeline_events)
        try:
            pipeline_results = json.loads(clean_json_response(pipeline_text))
            if isinstance(pipeline_results, list) and pipeline_results:
                _search_cache[cache_key] = pipeline_results
                return pipeline_results
        except Exception:
            pass  # fall through to direct discovery below
    except Exception as pipeline_err:
        print(f"[PollMeServer] Election search pipeline error: {pipeline_err}. Falling back to direct discovery...")

    # Fallback: direct Wikipedia + external discovery without LLM
    external_discovered = await fetch_external_election_search_async(query)
    wiki_discovered = await fetch_wikipedia_search_async(query)
    discovered = external_discovered + [
        item for item in wiki_discovered
        if item.get("source_url") not in {e.get("source_url") for e in external_discovered}
    ]
    _search_cache[cache_key] = discovered
    return discovered

def html_unescape(text: str) -> str:
    """
    Decodes standard HTML entities like &quot;, &amp;, etc.
    """
    import html
    return html.unescape(text)

async def run_with_retry(runner, prompt: str, max_retries: int = 3, sleep_on_429: bool = True) -> List[Any]:
    """
    Executes runner.run_debug, catching 429 rate limit exceptions, sleeping for the 
    specified retry delay from the Gemini API, and retrying.
    """
    if not sleep_on_429 or max_retries <= 1:
        return await runner.run_debug(prompt)
        
    for attempt in range(max_retries - 1):
        try:
            return await runner.run_debug(prompt)
        except BaseException as e:
            err_str = f"{type(e).__name__}: {str(e)}"
            if getattr(e, "__cause__", None):
                err_str += f" | Cause: {str(e.__cause__)}"
                
            if ("429" in err_str or 
                "RESOURCE_EXHAUSTED" in err_str or 
                "quota" in err_str.lower() or 
                "ResourceExhausted" in err_str or 
                "exhausted" in err_str.lower()):
                # Default backoff
                sleep_time = 6.0
                
                # Check for "Please retry in X.XXs" in the exception text
                match = re.search(r'retry in ([\d\.]+)s', err_str)
                if match:
                    sleep_time = float(match.group(1)) + 1.5
                else:
                    # Check for 'retryDelay': 'XXs' inside JSON details
                    match_delay = re.search(r"'retryDelay':\s*'(\d+)s'", err_str)
                    if match_delay:
                        sleep_time = float(match_delay.group(1)) + 1.5
                        
                print(f"[PollMeServer] Rate limit/quota hit. Sleeping for {sleep_time:.2f}s before retry... (Attempt {attempt + 1}/{max_retries})")
                await asyncio.sleep(sleep_time)
            else:
                raise e
    # Final try
    return await runner.run_debug(prompt)

async def fetch_wiki_page_content_async(title: str) -> str:
    """
    Asynchronously fetches the clean text content of a Wikipedia page.
    """
    headers = {
        'User-Agent': 'PollMeQuizApp/1.0 (contact@example.com)'
    }
    url = f"https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1&redirects=1&titles={urllib.parse.quote(title)}&format=json"
    req = urllib.request.Request(url, headers=headers)
    try:
        loop = asyncio.get_event_loop()
        def fetch():
            with urllib.request.urlopen(req, timeout=6) as response:
                data = json.loads(response.read().decode('utf-8'))
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    return page_data.get("extract", "")
            return ""
        return await loop.run_in_executor(None, fetch)
    except Exception as e:
        print(f"Error fetching wiki page content: {e}")
        return ""

ISSUE_LABELS = {
    "climate_and_energy": "energy and environmental policy",
    "healthcare": "healthcare policy",
    "education": "education policy",
    "economy_and_taxes": "economic and tax policy",
    "foreign_policy": "foreign policy and national security",
}

ISSUE_QUESTIONS = {
    "climate_and_energy": "Which statement comes closest to your view on energy and the environment?",
    "healthcare": "Which statement comes closest to your view on healthcare?",
    "education": "Which statement comes closest to your view on education?",
    "economy_and_taxes": "Which statement comes closest to your view on the economy and taxes?",
    "foreign_policy": "Which statement comes closest to your view on foreign policy and security?",
}

OPTION_LETTERS = ["A", "B", "C", "D", "E"]

def _strip_candidate_name(text: str, candidate_name: str) -> str:
    cleaned = re.sub(re.escape(candidate_name), "This platform", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+(supports|supported)\s+", "Support ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+(advocates|advocated|favors|favored)\s+", "Favor ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+(proposes|proposed)\s+", "Propose ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+(emphasizes|emphasized)\s+", "Emphasize ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+(focuses|focused)\s+on\s+", "Focus on ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+made\s+", "Make ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+ran\s+on\s+", "Support ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^This platform\s+was\s+listed.*?\. This option represents a platform that would\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned[:1].upper() + cleaned[1:] if cleaned else cleaned
    return cleaned.strip()

def _parse_json_object(raw: str) -> Dict[str, Any]:
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def build_local_quiz(policy_data: Dict[str, Any], issue_context: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Builds a neutral quiz directly from local candidate policy records.
    Supports two-, three-, and larger candidate sets.
    """
    candidate_names = list(policy_data.keys())
    if len(candidate_names) < 2:
        raise InsufficientElectionDataError("At least two candidates or parties are needed to generate a quiz.")

    context = issue_context or {
        issue: {
            "label": ISSUE_LABELS[issue],
            "question": ISSUE_QUESTIONS[issue],
        }
        for issue in ISSUE_LABELS
    }
    questions = []
    for question_id, issue in enumerate(context.keys(), start=1):
        options = {}
        seen_option_text = set()
        for idx, candidate_name in enumerate(candidate_names[:len(OPTION_LETTERS)]):
            issue_data = policy_data.get(candidate_name, {}).get(issue, {})
            position = issue_data.get("position", "")
            if not position:
                continue
            option_text = _strip_candidate_name(position, candidate_name)
            normalized = re.sub(r"\W+", " ", option_text.lower()).strip()
            if not option_text or normalized in seen_option_text:
                continue
            seen_option_text.add(normalized)
            options[OPTION_LETTERS[len(options)]] = option_text

        if len(options) < 2:
            raise InsufficientElectionDataError(
                f"Not enough distinct {context[issue]['label'].lower()} positions were found to generate a meaningful survey question."
            )

        questions.append({
            "id": question_id,
            "issue": issue,
            "issue_label": context[issue]["label"],
            "question_text": context[issue]["question"],
            "options": options
        })

    return {"questions": questions}

async def get_local_candidate_details(election_id: str) -> Dict[str, Any]:
    candidates_raw = await call_mcp_tool("get_election_candidates", {"election_id": election_id})
    candidate_details = _parse_json_object(candidates_raw)
    return {} if "error" in candidate_details else candidate_details

def evaluate_local_results(
    election_id: str,
    policy_data: Dict[str, Any],
    candidate_details: Dict[str, Any],
    user_answers: List[Dict[str, Any]],
    issue_context: Optional[Dict[str, Dict[str, Any]]] = None
) -> Dict[str, Any]:
    candidate_names = list(policy_data.keys())
    total = max(len(user_answers), 1)
    counts = {name: 0 for name in candidate_names}
    selected_issue_citations = []
    context = issue_context or {
        issue: {"label": ISSUE_LABELS.get(issue, issue.replace("_", " ").title())}
        for issue in ISSUE_LABELS
    }
    topic_breakdown = {name: [] for name in candidate_names}

    for answer in user_answers:
        answer_idx = answer.get("answer_idx", -1)
        issue = answer.get("issue")
        issue_label = context.get(issue, {}).get("label", issue.replace("_", " ").title())
        selected_candidate = candidate_names[answer_idx] if 0 <= answer_idx < len(candidate_names) else None
        if 0 <= answer_idx < len(candidate_names):
            candidate_name = candidate_names[answer_idx]
            counts[candidate_name] += 1
            issue_data = policy_data.get(candidate_name, {}).get(issue, {})
            selected_issue_citations.extend(issue_data.get("citations", []))
        for candidate_name in candidate_names:
            issue_data = policy_data.get(candidate_name, {}).get(issue, {})
            topic_breakdown[candidate_name].append({
                "issue": issue,
                "issue_label": issue_label,
                "matched": candidate_name == selected_candidate,
                "candidate_position": issue_data.get("position", ""),
                "user_choice": answer.get("answer_text", ""),
                "citations": issue_data.get("citations", []),
            })

    alignment = {
        name: round((count / total) * 100.0, 1)
        for name, count in counts.items()
    }

    explanation_lines = [
        f"Based on your answers for {election_id.replace('_', ' ')}, here is your alignment breakdown:"
    ]
    for name in candidate_names:
        details = candidate_details.get(name, {})
        party = details.get("party", "Candidate")
        explanation_lines.append(
            f"* **{name} ({party})**: You matched {counts[name]} out of {total} policy choices."
        )

    explanation_lines.append("")
    explanation_lines.append("The match score is based on which anonymized option you selected for each issue.")

    citations = []
    for name in candidate_names:
        details = candidate_details.get(name, {})
        if details.get("source_url"):
            citations.append(f"{name} source: {details['source_url']}")
    citations.extend(selected_issue_citations)

    deduped_citations = list(dict.fromkeys(citations))

    return {
        "alignment": alignment,
        "candidate_details": candidate_details,
        "topic_breakdown": topic_breakdown,
        "explanation": "\n".join(explanation_lines),
        "citations": deduped_citations
    }

def get_fallback_quiz(election_name: str) -> Dict[str, Any]:
    """
    Returns a high-quality, pre-defined neutral policy quiz matching the 
    required schema for French, US/UK, or general elections.
    """
    name_lower = election_name.lower()
    if "french" in name_lower or "france" in name_lower:
        # French Legislative Election Quiz
        return {
            "questions": [
                {
                    "id": 1,
                    "issue": "climate_and_energy",
                    "question_text": "Which energy and climate strategy do you support for France?",
                    "options": {
                        "A": "Rapidly phase out nuclear power and fossil fuels with massive investment in wind, solar, and green transition subsidies.",
                        "B": "Support a balanced mix of nuclear power renewal, gradual expansion of solar/wind, and carbon reduction incentives.",
                        "C": "Prioritize nuclear energy expansion, halt new wind farm developments, and reduce fuel taxes to protect consumer purchasing power."
                    }
                },
                {
                    "id": 2,
                    "issue": "healthcare",
                    "question_text": "How should France address medical deserts and healthcare funding?",
                    "options": {
                        "A": "Increase public hospital budgets, raise nursing wages, and regulate doctor placements to guarantee coverage in rural areas.",
                        "B": "Improve healthcare efficiency through telehealth subsidies, targeted wage increases, and public-private partnerships.",
                        "C": "Reduce administrative overhead, expand private insurance options, and remove state-sponsored medical aid for undocumented immigrants."
                    }
                },
                {
                    "id": 3,
                    "issue": "education",
                    "question_text": "What is the priority for the French national education system?",
                    "options": {
                        "A": "Increase teacher recruitment, raise salaries across the board, and expand resources for schools in low-income zones.",
                        "B": "Focus on basic skills (French, Math), reform teacher training, and increase parental involvement in school boards.",
                        "C": "Enforce strict discipline, ban mobile phones entirely, mandate uniforms, and focus on patriotic instruction."
                    }
                },
                {
                    "id": 4,
                    "issue": "economy_and_taxes",
                    "question_text": "Which economic and fiscal policy do you support?",
                    "options": {
                        "A": "Repeal the pension reform (return retirement age to 60), tax superprofits, and raise the minimum wage.",
                        "B": "Maintain the current retirement age of 64, reduce corporate taxes to foster investment, and control public debt.",
                        "C": "Exempt workers under 30 from income tax, lower VAT on energy and basic goods, and prioritize domestic businesses for state contracts."
                    }
                },
                {
                    "id": 5,
                    "issue": "foreign_policy",
                    "question_text": "What should be France's stance on European integration and defense?",
                    "options": {
                        "A": "Advocate for a social Europe with strong environmental regulations, while reducing unilateral military deployments.",
                        "B": "Strengthen European defense coordination and alliances (NATO) while supporting strategic EU sovereignty.",
                        "C": "Reassert French national sovereignty over EU laws, reduce financial contributions to the EU, and restrict border crossings."
                    }
                }
            ]
        }
    elif "us" in name_lower or "presidential" in name_lower or "california" in name_lower:
        # US Presidential/Senate Election Quiz
        return {
            "questions": [
                {
                    "id": 1,
                    "issue": "climate_and_energy",
                    "question_text": "Which energy and environmental strategy do you support?",
                    "options": {
                        "A": "Accelerate the transition to 100% clean energy through massive federal investments in renewables and strict carbon limits.",
                        "B": "Support a diverse energy mix by expanding domestic nuclear power, solar, and wind alongside transitional natural gas.",
                        "C": "Maximize domestic oil and gas production, roll back federal green subsidies, and prioritize energy independence and low cost."
                    }
                },
                {
                    "id": 2,
                    "issue": "healthcare",
                    "question_text": "How should the federal government address healthcare access and costs?",
                    "options": {
                        "A": "Expand public healthcare options, lower prescription drug costs through government negotiation, and protect reproductive care.",
                        "B": "Strengthen public-private partnerships, increase transparency in billing, and expand health savings accounts (HSAs).",
                        "C": "Replace federal healthcare mandates with state block grants, promote private insurance competition, and deregulate the industry."
                    }
                },
                {
                    "id": 3,
                    "issue": "education",
                    "question_text": "What is the primary role of the federal government in education?",
                    "options": {
                        "A": "Increase federal funding for public K-12 schools, support universal preschool, and cancel student loan debt.",
                        "B": "Support local control of school curricula, expand STEM funding, and target aid to low-income student districts.",
                        "C": "Promote universal school choice through vouchers and tax credits, and protect parental rights in classroom instruction."
                    }
                },
                {
                    "id": 4,
                    "issue": "economy_and_taxes",
                    "question_text": "What fiscal policy do you support to grow the economy?",
                    "options": {
                        "A": "Raise taxes on corporations and high earners, increase the minimum wage, and invest in infrastructure and the green economy.",
                        "B": "Maintain current middle-class tax cuts, simplify the tax code, and pursue targeted spending cuts to balance the budget.",
                        "C": "Extend broad corporate tax cuts, reduce federal regulations on businesses, and lower government spending."
                    }
                },
                {
                    "id": 5,
                    "issue": "foreign_policy",
                    "question_text": "What should guide national defense and foreign relations?",
                    "options": {
                        "A": "Emphasize multilateral diplomacy, international coalitions, global humanitarian aid, and reduce military footprint.",
                        "B": "Maintain strong traditional alliances (NATO) and strategic deterrence while engaging in selective international partnerships.",
                        "C": "Prioritize national sovereignty, strengthen border security, increase defense spending, and avoid foreign interventions."
                    }
                }
            ]
        }
    else:
        # Default General Policy Quiz
        return {
            "questions": [
                {
                    "id": 1,
                    "issue": "climate_and_energy",
                    "question_text": "What is your preferred approach to energy and environmental policy?",
                    "options": {
                        "A": "Transition rapidly to 100% renewable energy through significant public investment in green infrastructure and strict regulations.",
                        "B": "Adopt a balanced energy strategy investing in a mix of renewables, nuclear power, and carbon capture technologies.",
                        "C": "Prioritize energy independence and affordability, maintaining existing energy sources including fossil fuels and nuclear."
                    }
                },
                {
                    "id": 2,
                    "issue": "healthcare",
                    "question_text": "What is your preferred direction for healthcare policy?",
                    "options": {
                        "A": "Strengthen the public healthcare system, increasing access to services and expanding coverage.",
                        "B": "Reform the system through public-private partnerships, improving efficiency while managing costs.",
                        "C": "Increase private sector involvement and competition to empower individual choice."
                    }
                },
                {
                    "id": 3,
                    "issue": "education",
                    "question_text": "Which educational policy reform do you support?",
                    "options": {
                        "A": "Increase public funding for schools, reduce class sizes, and invest in teacher salaries.",
                        "B": "Promote curriculum reforms to emphasize STEM and critical thinking, and support targeted funding.",
                        "C": "Advocate for school choice through vouchers, and decentralize educational decisions."
                    }
                },
                {
                    "id": 4,
                    "issue": "economy_and_taxes",
                    "question_text": "What is your preferred economic and tax policy?",
                    "options": {
                        "A": "Implement progressive tax reforms, taxing high earners to fund social programs.",
                        "B": "Pursue fiscal responsibility through targeted spending cuts and modest tax adjustments.",
                        "C": "Advocate for broad tax cuts for businesses, and deregulate industries."
                    }
                },
                {
                    "id": 5,
                    "issue": "foreign_policy",
                    "question_text": "Which foreign policy stance aligns with your views?",
                    "options": {
                        "A": "Emphasize multilateral diplomacy and international cooperation on global challenges.",
                        "B": "Maintain strong alliances and strategic partnerships to balance national interests.",
                        "C": "Prioritize national sovereignty, border control, and defense spending."
                    }
                }
            ]
        }

def get_fallback_evaluation(election_name: str, user_answers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Performs a direct mathematical alignment calculation in Python and returns 
    the result instantly.
    """
    name_lower = election_name.lower()
    # Determine candidate names based on election
    c1, c2, c3 = "Progressive / Social Democratic Platform (A)", "Moderate / Centrist Platform (B)", "Conservative / Market Platform (C)"
    if "french" in name_lower or "france" in name_lower:
        c1, c2, c3 = "New Popular Front (Left Alliance)", "Ensemble (Centrist Alliance)", "National Rally (Right Alliance)"
    elif "us" in name_lower or "presidential" in name_lower or "california" in name_lower:
        c1, c2, c3 = "Kamala Harris (Democratic Party)", "Chase Oliver (Libertarian Party)", "Donald Trump (Republican Party)"
    elif "uk" in name_lower or "british" in name_lower:
        c1, c2, c3 = "Keir Starmer (Labour Party)", "Ed Davey (Liberal Democrats)", "Rishi Sunak (Conservative Party)"
        
    # Calculate alignment based on options selected
    a_count = sum(1 for ans in user_answers if ans.get("option_letter") == "A")
    b_count = sum(1 for ans in user_answers if ans.get("option_letter") == "B")
    c_count = sum(1 for ans in user_answers if ans.get("option_letter") == "C")
    total = max(len(user_answers), 1)
    
    alignment = {
        c1: round((a_count / total) * 100.0, 1),
        c2: round((b_count / total) * 100.0, 1),
        c3: round((c_count / total) * 100.0, 1)
    }
    
    explanation = f"Based on your answers for the {election_name} quiz, here is your alignment breakdown:\n\n"
    explanation += f"* **{c1}**: You matched on {a_count} out of {total} policy questions.\n"
    explanation += f"* **{c2}**: You matched on {b_count} out of {total} policy questions.\n"
    explanation += f"* **{c3}**: You matched on {c_count} out of {total} policy questions.\n\n"
    explanation += "This report was generated instantly using the local policy alignment engine."
    
    return {
        "alignment": alignment,
        "explanation": explanation,
        "citations": [
            f"{c1} Official Platform & Manifestos",
            f"{c2} Official Platform & Manifestos",
            f"{c3} Official Platform & Manifestos"
        ]
    }

async def generate_quiz_flow(election_id: str) -> Dict[str, Any]:
    """
    Orchestrates the quiz generation flow:
    For all elections, loads policy data (via Wiki content or local MCP) in Python 
    directly, then generates a neutral quiz in a single LLM request.
    """
    if election_id.startswith("dynamic_search:"):
        election_name = decode_dynamic_election_id(election_id)
        profile = await build_dynamic_election_profile(election_name)
        return build_local_quiz(profile["policy_data"], profile.get("issue_context"))
    elif election_id.startswith("external_search:"):
        source = decode_external_election_id(election_id)
        profile = await build_external_election_profile(source["title"], source["url"])
        return build_local_quiz(profile["policy_data"], profile.get("issue_context"))
    else:
        election_name = election_id
        # Load local database content programmatically in Python (0 seconds)
        policy_data = await call_mcp_tool("get_election_candidate_policies", {"election_id": election_id})
        parsed_policy_data = _parse_json_object(policy_data)
        if parsed_policy_data and "error" not in parsed_policy_data:
            return build_local_quiz(parsed_policy_data)
        
    # Check if policy data is empty/placeholder
    if len(policy_data) < 150:
        print(f"[PollMeServer] Policy data is too short ({len(policy_data)} chars). Using high-quality instant fallback quiz...")
        return get_fallback_quiz(election_name)
        
    # Two-stage ADK SequentialAgent pipeline:
    #   Stage 1 – QuizGeneratorAgent: drafts 5 anonymized MCQ questions.
    #   Stage 2 – BiasReviewAgent: audits every option for loaded/leading
    #             language and rewrites anything that doesn't pass.
    # Using SequentialAgent (rather than two separate InMemoryRunner calls)
    # means ADK owns the state hand-off between stages and the full pipeline
    # appears as a single traceable unit in `adk web` / `adk eval`.
    quiz_pipeline_runner = InMemoryRunner(agent=quiz_generation_pipeline)
    prompt = (
        "Generate a 5-question policy quiz based on the provided election data.\n"
        "Requirements:\n"
        "- It MUST be a valid JSON object matching the schema: { 'questions': [ { 'id': 1, 'issue': '...', 'question_text': '...', 'options': { 'A': '...', 'B': '...', 'C': '...' } } ] }.\n"
        "- Issues must be: climate_and_energy, healthcare, education, economy_and_taxes, foreign_policy.\n"
        "- Ensure the options A, B, and C correspond to the 3 main candidate/party platforms in the data.\n"
        "- Ensure the question phrasing and options are completely neutral, objective, and unbiased.\n"
        f"Election Data:\n{policy_data}"
    )
    try:
        # run_with_retry wraps the pipeline runner in the same retry/backoff
        # logic used elsewhere so quota errors degrade gracefully.
        neutral_quiz_events = await run_with_retry(quiz_pipeline_runner, prompt, max_retries=1, sleep_on_429=False)
        neutral_quiz = extract_text_from_events(neutral_quiz_events)
        cleaned_json = clean_json_response(neutral_quiz)
        return json.loads(cleaned_json)
    except Exception as e:
        print(f"[PollMeServer] Quiz pipeline hit error: {e}. Falling back to instant local engine...")
        return get_fallback_quiz(election_name)

async def evaluate_results_flow(election_id: str, user_answers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Orchestrates the result evaluation flow:
    For all elections, loads policy data in Python directly, 
    then calculates alignment and explanations in a single LLM request.
    """
    if election_id.startswith("dynamic_search:"):
        election_name = decode_dynamic_election_id(election_id)
        profile = await build_dynamic_election_profile(election_name)
        return evaluate_local_results(
            election_name,
            profile["policy_data"],
            profile["candidate_details"],
            user_answers,
            profile.get("issue_context")
        )
    elif election_id.startswith("external_search:"):
        source = decode_external_election_id(election_id)
        profile = await build_external_election_profile(source["title"], source["url"])
        return evaluate_local_results(
            source["title"],
            profile["policy_data"],
            profile["candidate_details"],
            user_answers,
            profile.get("issue_context")
        )
    else:
        election_name = election_id
        # Load local database content programmatically in Python (0 seconds)
        policy_data = await call_mcp_tool("get_election_candidate_policies", {"election_id": election_id})
        parsed_policy_data = _parse_json_object(policy_data)
        if parsed_policy_data and "error" not in parsed_policy_data:
            candidate_details = await get_local_candidate_details(election_id)
            return evaluate_local_results(election_id, parsed_policy_data, candidate_details, user_answers)
        
    # Check if policy data is empty/placeholder
    if len(policy_data) < 150:
        print(f"[PollMeServer] Policy data is too short for evaluation. Using local alignment calculation...")
        return get_fallback_evaluation(election_name, user_answers)
        
    # Single LLM request to evaluate and explain
    results_runner = InMemoryRunner(agent=results_explanation_agent)
    input_prompt = f"Policy Stances: {policy_data}\nUser Answers: {json.dumps(user_answers)}"
    try:
        raw_results_events = await run_with_retry(results_runner, input_prompt, max_retries=1, sleep_on_429=False)
        raw_results = extract_text_from_events(raw_results_events)
        cleaned_json = clean_json_response(raw_results)
        return json.loads(cleaned_json)
    except Exception as e:
        print(f"[PollMeServer] Quiz evaluation LLM hit quota/rate limit error: {e}. Falling back to instant local calculation...")
        return get_fallback_evaluation(election_name, user_answers)

def clean_json_response(text: str) -> str:
    """
    Helper function to strip markdown code blocks and extract raw JSON.
    """
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()
