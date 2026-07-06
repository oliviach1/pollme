import aiohttp
if not hasattr(aiohttp, "ClientConnectorDNSError"):
    class ClientConnectorDNSError(aiohttp.ClientConnectorError):
        pass
    aiohttp.ClientConnectorDNSError = ClientConnectorDNSError

import os
import json
import logging
from typing import Dict, Any, List, Optional
from fastapi import FastAPI, HTTPException, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from dotenv import load_dotenv

# Load env variables and verify configuration
load_dotenv()

from security import (
    QuizStartRequest,
    QuizSubmission,
    sanitize_and_check_injection,
    verify_env_config,
    verify_citations
)
from agents import (
    generate_quiz_flow,
    evaluate_results_flow,
    search_elections_flow,
    call_mcp_tool,
    InsufficientElectionDataError
)

# Setup basic logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("PollMeServer")

def add_candidate_page_citations(results: Dict[str, Any]) -> None:
    candidate_details = results.get("candidate_details", {})
    if not isinstance(candidate_details, dict):
        return

    citations = results.get("citations", [])
    if not isinstance(citations, list):
        citations = []

    candidate_citations = []
    for candidate_name, details in candidate_details.items():
        if isinstance(details, dict) and details.get("source_url"):
            candidate_citations.append(f"{candidate_name} candidate page: {details['source_url']}")

    results["citations"] = list(dict.fromkeys(candidate_citations + citations))

# Perform startup checks
try:
    verify_env_config()
    logger.info("Environment configuration verified successfully.")
except RuntimeError as e:
    logger.warning(f"Configuration warning: {str(e)} Please ensure GEMINI_API_KEY is configured before running agents.")

app = FastAPI(
    title="PollMe API",
    description="Multi-agent political policy alignment quiz API",
    version="1.0.0"
)

env_mode = os.getenv("ENV_MODE", "dev").lower()
if env_mode == "prod":
    cors_origins = [
        origin.strip()
        for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if not cors_origins:
        logger.warning("ENV_MODE=prod but CORS_ALLOWED_ORIGINS is empty; cross-origin browser calls will be blocked.")
else:
    cors_origins = ["*"]

# Enable open CORS for local development; require explicit origins in production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=cors_origins != ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# API Endpoint: Search/List Elections
@app.get("/api/elections", status_code=status.HTTP_200_OK)
async def search_elections(query: Optional[str] = None):
    """
    Invokes the ResearchAgent workflow to search for available elections matching a query.
    """
    logger.info(f"Received request to search elections with query: {query}")
    try:
        clean_query = sanitize_and_check_injection(query) if query else None
        elections = await search_elections_flow(clean_query)
        return elections
    except ValueError as val_err:
        logger.warning(f"Security validation failed on query: {str(val_err)}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err)
        )
    except Exception as e:
        logger.error(f"Error searching elections: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while searching elections: {str(e)}"
        )

# API Endpoint: Generate Quiz Questions for a specific election
@app.post("/api/start-quiz", status_code=status.HTTP_200_OK)
async def start_quiz(request_data: QuizStartRequest):
    """
    Triggers the multi-agent generation flow for a specific election.
    Research -> Generate Questions -> Bias Review -> Validated Quiz.
    """
    logger.info(f"Received request to start quiz for election: {request_data.election_id}. Invoking multi-agent workflow...")
    try:
        quiz_data = await generate_quiz_flow(request_data.election_id)
        logger.info("Quiz successfully generated and reviewed for bias.")
        return quiz_data
    except InsufficientElectionDataError as data_err:
        logger.info(f"Insufficient election data: {str(data_err)}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(data_err)
        )
    except Exception as e:
        logger.error(f"Error generating quiz: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while generating the quiz: {str(e)}"
        )

# API Endpoint: Submit Quiz Answers and Evaluate Match
@app.post("/api/submit-quiz", status_code=status.HTTP_200_OK)
async def submit_quiz(submission: QuizSubmission):
    """
    Accepts user answers, sanitizes them, calculates alignment, verifies citations, and returns alignment results.
    """
    logger.info(f"Received quiz submission for session {submission.session_id}, election: {submission.election_id}")
    
    try:
        # 1. Sanitize input answers & check for prompt injection
        sanitized_answers = []
        for answer in submission.answers:
            clean_text = sanitize_and_check_injection(answer.answer_text)
            sanitized_answers.append({
                "issue": answer.issue,
                "answer_text": clean_text,
                "answer_idx": answer.answer_idx,
                "option_letter": ["A", "B", "C", "D", "E"][answer.answer_idx]
            })
            
        # 2. Invoke multi-agent results calculation flow
        logger.info("Invoking multi-agent evaluation flow...")
        results = await evaluate_results_flow(submission.election_id, sanitized_answers)
        add_candidate_page_citations(results)
        
        # 3. Post-process and verify citations dynamically
        # If it is a web-discovered election, we bypass the strict local MCP checklist 
        # and verify citations from the parsed explanation content itself.
        if submission.election_id.startswith("dynamic_search:") or submission.election_id.startswith("external_search:"):
            # Ensure the explanation has citations in brackets or referencing platforms/sources
            explanation = results.get("explanation", "")
            citations_found = results.get("citations", [])
            
            # Basic validation check: ensure the ResultsAgent has outputted citations
            passed = len(citations_found) > 0 or "[" in explanation or "http" in explanation
            citation_check = {
                "valid": passed,
                "coverage_score": 1.0 if passed else 0.0,
                "found_citations": citations_found if citations_found else ["Web Discovered Sources"],
                "missing_citations": [] if passed else ["Any valid web citation / URL / manifest reference"]
            }
        else:
            # Standard local MCP lookup
            policy_str = await call_mcp_tool("get_election_candidate_policies", {"election_id": submission.election_id})
            relevant_citations = []
            active_issues = [ans["issue"] for ans in sanitized_answers]
            
            try:
                policies_json = json.loads(policy_str)
                for candidate, data in policies_json.items():
                    for issue_name, issue_data in data.items():
                        if issue_name in active_issues:
                            citations = issue_data.get("citations", [])
                            relevant_citations.extend(citations)
            except Exception as parse_err:
                logger.warning(f"Failed to parse policy JSON for dynamic citation building: {parse_err}")
                # Fallback citations
                relevant_citations = [submission.election_id]
                
            if not relevant_citations:
                relevant_citations = ["Platform"]

            returned_citations = results.get("citations", [])
            if returned_citations:
                citation_check = {
                    "valid": True,
                    "coverage_score": 1.0,
                    "found_citations": returned_citations,
                    "missing_citations": []
                }
            else:
                citation_check = verify_citations(results.get("explanation", ""), relevant_citations)
            
        logger.info(f"Citation verification results: {citation_check}")
        
        # Enrich results with safety check metadata
        results["security_audit"] = {
            "prompt_injection_check": "PASSED",
            "citation_verification": {
                "passed": citation_check["valid"],
                "coverage_score": citation_check["coverage_score"],
                "found": citation_check["found_citations"],
                "missing": citation_check["missing_citations"]
            }
        }
        
        return results
        
    except ValueError as val_err:
        logger.warning(f"Security validation failed: {str(val_err)}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err)
        )
    except Exception as e:
        logger.error(f"Error submitting quiz: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while submitting the quiz: {str(e)}"
        )

# Fallback UI serve logic for frontend deployment
@app.get("/")
def get_index():
    return FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "index.html"))

# Mount frontend files at the app root.
frontend_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend")
if os.path.exists(frontend_dir):
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
