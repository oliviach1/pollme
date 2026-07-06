---
name: pollme-quiz
description: Generates a neutral, source-cited 5-question quiz on candidates' stated policy positions, scores the user's alignment with each candidate, and explains every match with a citation. Use when a user asks to be quizzed on or compare candidate positions without a recommendation.
---

# Skill: pollme-quiz

## What this skill does
PollMe generates a neutral, source-cited 5-question multiple-choice quiz
comparing candidates' actual stated positions across 5 policy areas:
Climate & Energy, Healthcare, Education, Economy & Taxes, and Foreign Policy.
It then calculates how closely a user's chosen answers align with each
candidate's platform and explains every alignment claim with a citation.

This skill deliberately does **not** tell the user who to vote for. Its
purpose is to surface what candidates have actually said, let the user
respond to those positions without knowing which candidate holds each view,
and then show the match -- in that order.

## When to invoke
Use this skill when a user asks any variation of:
- "quiz me on candidate positions"
- "help me understand what [candidates] say about [topic]"
- "compare candidates on [issue] without telling me who to pick"
- "which candidate matches my views?"

Do NOT invoke for requests to rank, endorse, or argue for a candidate.

## How to run locally

### Interactive terminal (ADK CLI)
```bash
# From the PollMe project root:
adk run pollme_agent
```

### Browser Dev UI with live agent graph
```bash
adk web
# then open http://localhost:8000
```

### One-shot via the convenience wrapper
```bash
./scripts/run_local.sh
```

## Inputs
A free-text prompt describing which election or candidates to quiz on.
Examples:
- "Quiz me on the 2024 US Presidential Election"
- "Generate a quiz for the California Senate 2024 race"
- "Find elections about climate policy"

## Output
A 5-question anonymized multiple-choice quiz followed by alignment scores
and a sourced explanation once the user submits answers.

## Architecture: the two ADK agent pipelines inside this skill

### Election Search Pipeline (SequentialAgent)
`SearchHelperAgent` → `ResearchAgent`
Identifies matching elections from a free-text query, then enriches each
with live candidate policy data from the MCP server or web.

### Quiz Generation Pipeline (SequentialAgent)
`QuizGeneratorAgent` → `BiasReviewAgent`
Produces 5 neutral anonymized policy questions, then independently audits
every question and option for loaded or candidate-revealing language.

The `ResultsExplanationAgent` runs separately after the user submits
answers, calculating alignment and sourcing every claim to an MCP citation.
