import math
import re

from app.schemas.agent import AgentRunResponse, AgentStep


# Exact prefixes emitted by this application's existing LLM/self-correction services.
# Other answer text requires a case oracle; a generic word blacklist is not a verifier.
_FAILURE_PREFIXES = (
    "当前未配置可用的 LLM 服务，以下是本地兜底回答。",
    "LLM API 调用失败，已返回本地兜底结果。",
    "Planner failed:", "Executor failed:", "Self-correction failed for task:",
)


def execution_failures(response: AgentRunResponse, task_memory: object | None = None) -> list[str]:
    failures = []
    answer = response.result.strip()
    if not answer:
        failures.append("The answer is empty.")
    if answer.startswith(_FAILURE_PREFIXES):
        failures.append("The service returned an explicit error or local fallback response.")
    if response.task_type in {"planning_failed", "self_correction_failed"}:
        failures.append(f"Task execution failed: {response.task_type}.")
    if any(step.status != "done" for step in response.steps):
        failures.append("At least one final-attempt tool step did not complete successfully.")
    status = getattr(task_memory, "status", None)
    if status is not None and status != "completed":
        failures.append(f"Task memory records a non-completed execution: {status}.")
    return failures


def task_success_rate(response: AgentRunResponse, *, verified: bool = False) -> float:
    """A non-empty answer alone never proves task success."""
    return float(verified is True and not execution_failures(response))


def tool_name(step: AgentStep) -> str:
    # Executor emits exactly this format for successful calls.
    match = re.fullmatch(r"tool=([A-Za-z_][A-Za-z0-9_.-]*)", step.detail.strip())
    return match.group(1) if match else ""


def successful_tools(response: AgentRunResponse) -> set[str]:
    return {tool_name(step) for step in response.steps if step.status == "done" and tool_name(step)}


def tool_usage_accuracy(response: AgentRunResponse, expected_tools: list[str]) -> float:
    """Set overlap penalizes missing and unexpected calls; duplicates add no credit."""
    expected, used = set(expected_tools), successful_tools(response)
    if any(step.status != "done" or not tool_name(step) for step in response.steps):
        return 0.0
    union = expected | used
    return len(expected & used) / len(union) if union else 1.0


def keyword_coverage(answer: str, expected_keywords: list[str]) -> float:
    terms = {term.strip().casefold() for term in expected_keywords if term.strip()}
    if not terms:
        return 0.0
    lowered, matched = answer.casefold(), 0
    for term in terms:
        pattern = re.escape(term)
        if re.match(r"[a-z0-9_]", term):
            pattern = r"(?<![a-z0-9_])" + pattern
        if re.search(r"[a-z0-9_]$", term):
            pattern += r"(?![a-z0-9_])"
        matched += re.search(pattern, lowered) is not None
    return matched / len(terms)


def feature_coverage(answer: str, expected_features: list[str]) -> float:
    return keyword_coverage(answer, expected_features)


def reflection_score(task_memory: object | None) -> float:
    reflection = getattr(task_memory, "reflection_result", None)
    if not isinstance(reflection, dict):
        return 0.0
    try:
        value = float(reflection.get("score", 0.0))
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.0


def retry_efficiency(task_memory: object | None, max_retry: int = 2) -> float:
    value = getattr(task_memory, "retry_count", None)
    if type(value) is not int or value < 0:
        return 0.0
    return max(0.0, 1.0 - value / max(1, max_retry + 1))
