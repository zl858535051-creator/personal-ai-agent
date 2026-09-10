from types import SimpleNamespace

import pytest

from app.evaluation import AgentEvaluator, EvaluationCase
from app.evaluation.metrics import (
    keyword_coverage,
    reflection_score,
    task_success_rate,
    tool_usage_accuracy,
)
from app.schemas.agent import AgentRunResponse, AgentStep


def response(answer="SQL injection requires validation.", *, steps=None):
    return AgentRunResponse(
        task_id=1,
        task_type="general_analysis",
        result=answer,
        steps=steps or [],
    )


def confident_memory():
    return SimpleNamespace(
        status="completed", reflection_result={"success": True, "score": 1.0}, retry_count=0
    )


def test_nonempty_answer_is_not_proof_of_task_success():
    result = AgentEvaluator().evaluate(
        EvaluationCase("unverified", "No answer oracle", "What is 2 + 2?"),
        response("The answer is 5."),
        confident_memory(),
    )
    assert result.success is False
    assert task_success_rate(response("The answer is 5.")) == 0.0


def test_matching_keywords_and_self_assessment_do_not_prove_correctness():
    case = EvaluationCase(
        "keywords", "Keyword stuffing", "Explain SQL injection prevention",
        expected_keywords=["SQL", "injection"], expected_features=["validation"],
    )
    result = AgentEvaluator().evaluate(case, response(), confident_memory())
    assert result.success is False


@pytest.mark.parametrize("answer", [
    "当前未配置可用的 LLM 服务，以下是本地兜底回答。 SQL injection validation",
    "LLM API 调用失败，已返回本地兜底结果。 SQL injection validation",
    "Executor failed: SQL injection validation",
])
def test_error_and_fallback_text_cannot_pass(answer):
    case = EvaluationCase(
        "fallback", "Fallback", "Explain SQL injection",
        expected_keywords=["SQL", "injection"], expected_features=["validation"],
    )
    assert AgentEvaluator().evaluate(case, response(answer), confident_memory()).success is False


def test_failed_tool_call_gets_no_successful_tool_credit():
    failed = AgentStep(name="Search", status="failed", detail="tool=knowledge_search")
    assert tool_usage_accuracy(response(steps=[failed]), ["knowledge_search"]) == 0.0


def test_unexpected_tool_call_is_not_perfect_accuracy():
    unexpected = AgentStep(name="Other", status="done", detail="tool=unexpected_tool")
    assert tool_usage_accuracy(response(steps=[unexpected]), []) == 0.0


def test_keyword_substring_is_not_a_whole_word_match():
    assert keyword_coverage("database", ["data"]) == 0.0


@pytest.mark.parametrize("value", ["bad", None, float("nan"), float("inf"), -1.0, 99.0])
def test_untrusted_reflection_score_stays_finite_and_bounded(value):
    memory = SimpleNamespace(reflection_result={"score": value})
    score = reflection_score(memory)
    assert 0.0 <= score <= 1.0
