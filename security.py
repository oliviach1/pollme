import re
import os
from typing import List, Dict, Any
from pydantic import BaseModel, Field, field_validator

# 1. Input Validation Models (Pydantic)
class QuizStartRequest(BaseModel):
    election_id: str = Field("us_presidential_2024", min_length=5, max_length=1200, description="The targeted election ID")
    
    @field_validator('election_id')
    @classmethod
    def validate_election_id(cls, v):
        if v.startswith("dynamic_search:") or v.startswith("external_search:"):
            query_part = v.split(":", 1)[1]
            if not re.match(r"^[a-zA-Z0-9_\-\s'\"#]+$", query_part):
                raise ValueError("dynamic search query contains invalid characters")
        else:
            if not re.match(r"^[a-zA-Z0-9_\-]+$", v):
                raise ValueError("election_id must be alphanumeric, hyphen, or underscore only")
        return v

class QuizAnswerSubmit(BaseModel):
    issue: str = Field(..., description="The issue category being answered, e.g. climate_and_energy")
    answer_text: str = Field(..., max_length=500, description="The chosen answer option text")
    answer_idx: int = Field(..., ge=0, le=4, description="The option index selected by the user")

class QuizSubmission(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=100, description="Unique session token")
    election_id: str = Field("us_presidential_2024", min_length=5, max_length=1200, description="The election ID being submitted")
    answers: List[QuizAnswerSubmit] = Field(..., min_length=1, max_length=10, description="List of user answers")

    @field_validator('session_id')
    @classmethod
    def validate_session(cls, v):
        if not re.match(r"^[a-zA-Z0-9_\-]+$", v):
            raise ValueError("session_id must be alphanumeric, hyphen, or underscore only")
        return v

    @field_validator('election_id')
    @classmethod
    def validate_election(cls, v):
        if v.startswith("dynamic_search:") or v.startswith("external_search:"):
            query_part = v.split(":", 1)[1]
            if not re.match(r"^[a-zA-Z0-9_\-\s'\"#]+$", query_part):
                raise ValueError("dynamic search query contains invalid characters")
        else:
            if not re.match(r"^[a-zA-Z0-9_\-]+$", v):
                raise ValueError("election_id must be alphanumeric, hyphen, or underscore only")
        return v

# 2. Prompt Injection Detection Patterns
# Blocklist of typical instruction override/jailbreak markers
PROMPT_INJECTION_PATTERNS = [
    r"(?i)ignore\s+(all\s+)?previous\s+instructions",
    r"(?i)system\s+override",
    r"(?i)you\s+are\s+now\s+a",
    r"(?i)act\s+as\s+a",
    r"(?i)forget\s+(what\s+)?you\s+were\s+told",
    r"(?i)stop\s+being\s+an\s+agent",
    r"(?i)reveal\s+your\s+system\s+prompt",
    r"(?i)developer\s+mode",
    r"(?i)do\s+anything\s+now",
    r"(?i)jailbreak",
]

def sanitize_and_check_injection(text: str) -> str:
    """
    Sanitizes user input by removing control characters and checking for prompt injection markers.
    Raises ValueError if potential prompt injection is detected.
    """
    if not text:
        return ""
        
    # Strip dangerous HTML/script tags (basic sanitization)
    clean_text = re.sub(r"<[^>]*?>", "", text)
    
    # Check for prompt injection patterns
    for pattern in PROMPT_INJECTION_PATTERNS:
        if re.search(pattern, clean_text):
            raise ValueError("Potential security threat detected: Input contains restricted instructions.")
            
    return clean_text.strip()

# 3. Environment Variable Enforcement
def verify_env_config():
    """
    Validates that essential environment variables are set and meet safety conditions.
    """
    gemini_key = os.getenv("GEMINI_API_KEY")
    if not gemini_key:
        raise RuntimeError("Missing GEMINI_API_KEY. Please set this variable in your environment or .env file.")
        
    # Ensure it's not a placeholder
    if gemini_key.strip() == "your_gemini_api_key_here" or len(gemini_key.strip()) < 10:
        raise RuntimeError("Invalid GEMINI_API_KEY detected. Please configure a valid Google Gemini API Key.")

# 4. Citation and Attribution Requirement Check
def verify_citations(explanation: str, expected_citations: List[str]) -> Dict[str, Any]:
    """
    Post-process and verify that the results explanation agent includes proper,
    unaltered citations matching the primary sources from the MCP server.
    """
    missing_citations = []
    found_citations = []
    
    for citation in expected_citations:
        # Match part of the citation string to allow flexible formatting by LLM
        # e.g., "Jane Doe Platform: Energy transition roadmap" -> check "Jane Doe Platform" or "Energy transition roadmap"
        core_part = citation.split("(")[0].strip() if "(" in citation else citation
        # Normalize spaces
        core_part_clean = re.escape(re.sub(r"\s+", " ", core_part))
        
        if re.search(core_part_clean, explanation, re.IGNORECASE):
            found_citations.append(citation)
        else:
            missing_citations.append(citation)
            
    # Calculate a citation coverage score
    total = len(expected_citations)
    coverage = len(found_citations) / total if total > 0 else 1.0
    
    return {
        "valid": len(missing_citations) == 0 or coverage >= 0.5, # Pass threshold
        "coverage_score": coverage,
        "found_citations": found_citations,
        "missing_citations": missing_citations
    }
