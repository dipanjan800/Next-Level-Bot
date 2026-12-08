"""Worker advisory package (deterministic baseline, prompts, LangGraph DAG, DB state)."""

from worker.advisory.failure_counter import (
    get_failure_count,
    record_failure,
    record_success,
    reset_counter,
)
from worker.advisory.graph import (
    AdvisoryGraphState,
    LlmFn,
    build_graph,
    build_risk_only_graph,
    parse_risk_json,
)
from worker.advisory.health import (
    KILL_LLM_TIMEOUT_THRESHOLD,
    on_llm_failure,
    on_llm_success,
)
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
from worker.advisory.quota import check_and_increment_quota, get_quota_status
from worker.advisory.state import save_advisory
from worker.advisory.template import build_template_advisory

__all__ = [
    "BEAR_SYSTEM_PROMPT",
    "BULL_SYSTEM_PROMPT",
    "KILL_LLM_TIMEOUT_THRESHOLD",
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
    "build_risk_only_graph",
    "build_template_advisory",
    "check_and_increment_quota",
    "generate_llm_advisory",
    "get_failure_count",
    "get_quota_status",
    "on_llm_failure",
    "on_llm_success",
    "parse_risk_json",
    "record_failure",
    "record_success",
    "reset_counter",
    "save_advisory",
]
