from app.schemas.agent import AgentRunResponse


def task_success_rate(response: AgentRunResponse) -> float:
    return 1.0 if response.result and response.result.strip() else 0.0


def tool_usage_accuracy(response: AgentRunResponse, expected_tools: list[str]) -> float:
    if not expected_tools:
        return 1.0
    used_tools = {_extract_tool_name(step.detail) for step in response.steps}
    used_tools.discard("")
    matched = sum(1 for tool in expected_tools if tool in used_tools)
    return matched / len(expected_tools)


def keyword_coverage(answer: str, expected_keywords: list[str]) -> float:
    if not expected_keywords:
        return 1.0
    lowered = answer.lower()
    matched = sum(1 for keyword in expected_keywords if keyword.lower() in lowered)
    return matched / len(expected_keywords)


def feature_coverage(answer: str, expected_features: list[str]) -> float:
    if not expected_features:
        return 1.0
    lowered = answer.lower()
    matched = sum(1 for feature in expected_features if feature.lower() in lowered)
    return matched / len(expected_features)


def reflection_score(task_memory: object | None) -> float:
    reflection = getattr(task_memory, "reflection_result", None) if task_memory else None
    if not isinstance(reflection, dict):
        return 0.0
    return float(reflection.get("score", 0.0))


def retry_efficiency(task_memory: object | None, max_retry: int = 2) -> float:
    retry_count = getattr(task_memory, "retry_count", 0) if task_memory else 0
    retry_count = max(0, int(retry_count))
    return max(0.0, 1.0 - (retry_count / max(1, max_retry + 1)))


def _extract_tool_name(detail: str) -> str:
    marker = "tool="
    if marker not in detail:
        return ""
    return detail.split(marker, 1)[1].split()[0].strip()

