"""
PollMe ADK Agent Entry Point
=============================
This module exposes `root_agent` so the ADK CLI can discover and run
the PollMe multi-agent system via:

    adk run pollme_agent          # interactive terminal
    adk web                       # browser Dev UI with agent graph
    adk deploy cloud_run ...      # Cloud Run deployment

root_agent is the quiz_generation_pipeline SequentialAgent:
  QuizGeneratorAgent → BiasReviewAgent

This is the primary user-facing workflow: a user provides an election,
the pipeline generates a neutral 5-question quiz, and the BiasReviewAgent
audits every option for loaded language before it reaches the user.

For election search (SearchHelperAgent → ResearchAgent) and results
evaluation (ResultsExplanationAgent), see agents.py -- those pipelines
are invoked by server.py's REST endpoints and are also ADK agents, but
the quiz pipeline is the most illustrative single entry point for the
`adk run` demo.
"""

import sys
import os

# Add the parent directory to sys.path so agents.py can be imported
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

# Import the SequentialAgent pipeline as root_agent.
# ADK's discovery convention requires a module-level variable named exactly
# `root_agent` -- this is what `adk run` / `adk web` look for.
from agents import quiz_generation_pipeline as root_agent  # noqa: F401
