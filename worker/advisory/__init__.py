"""Worker advisory package (deterministic baseline, prompts, LangGraph DAG, DB state)."""

from worker.advisory.graph import AdvisoryGraphState, LlmFn, build_graph, parse_risk_json
from worker.advisory.llm_advisory import assemble_advisory_from_state, generate_llm_advisory
from worker.advisory.ollama import OllamaClient
from worker.advisory.openrouter import OpenRouterClient
from worker.advisory.prompts import (
    BEAR_SYSTEM_PROMPT,
    BULL_SYSTEM_PROMPT,
    PROMPT_VERSION,
    RISK_SYSTEM_PROMPT,
    build_facts_prompt,
)
from worker.advisory.provider import ChainedLLMClient, LLMClient
from worker.advisory.state import save_advisory
from worker.advisory.template import build_template_advisory

__all__ = [
    "BEAR_SYSTEM_PROMPT",
    "BULL_SYSTEM_PROMPT",
    "PROMPT_VERSION",
    "RISK_SYSTEM_PROMPT",
    "AdvisoryGraphState",
    "ChainedLLMClient",
    "LLMClient",
    "LlmFn",
    "OllamaClient",
    "OpenRouterClient",
    "assemble_advisory_from_state",
    "build_facts_prompt",
    "build_graph",
    "build_template_advisory",
    "generate_llm_advisory",
    "parse_risk_json",
    "save_advisory",
]
