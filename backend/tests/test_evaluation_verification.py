import json
from types import SimpleNamespace

import pytest

from app.evaluation import (
    AgentEvaluator, EvaluationCase, EvaluationReport, EvaluationResult, VerificationResult,
)
from app.evaluation.metrics import keyword_coverage, retry_efficiency, tool_usage_accuracy
from app.evaluation.runner import load_cases
from app.schemas.agent import AgentRunResponse, AgentStep


def answer(text="4", steps=None):
    return AgentRunResponse(task_id=1, task_type="general_analysis", result=text, steps=steps or [])


def arithmetic_case(**kwargs):
    return EvaluationCase("arithmetic", "Addition", "Return only 2 + 2", **kwargs)


@pytest.mark.parametrize("text,expected", [
    ("4", "passed"), (" 4\n", "passed"), ("5", "failed"),
    ("The answer is not 4", "failed"), ("", "failed"), (" \n", "failed"),
])
def test_reference_answer_checks_actual_correctness(text, expected):
    result = AgentEvaluator().evaluate(arithmetic_case(expected_answers=["4"]), answer(text))
    assert result.status == expected
    assert result.success == (expected == "passed")
    assert result.score == (100.0 if result.success else 0.0)
    assert result.details["reasons"]


def test_reference_comparison_preserves_meaningful_case_signs_and_units():
    case = arithmetic_case(expected_answers=["10 mA", "+10 mA"])
    for text in ("10 MA", "-10 mA", "10 A"):
        assert not AgentEvaluator().evaluate(case, answer(text)).success
    assert AgentEvaluator().evaluate(case, answer("+10  mA")).success


def test_high_self_score_cannot_override_wrong_reference():
    memory = SimpleNamespace(reflection_result={"success": True, "score": 99}, retry_count=0)
    result = AgentEvaluator().evaluate(arithmetic_case(expected_answers=["4"]), answer("5"), memory)
    assert result.status == "failed"
    assert result.score == 0.0


def test_keyword_only_legacy_cases_are_unverified():
    case = arithmetic_case(expected_keywords=["4"], expected_features=["4"])
    result = AgentEvaluator().evaluate(case, answer())
    assert result.status == "unverified"
    assert result.metrics["keyword_coverage"] == 1.0
    assert result.metrics["task_success_rate"] == 0.0


@pytest.mark.parametrize("step,reason", [
    (None, "Missing successful tools"),
    (AgentStep(name="Search", status="failed", detail="tool=knowledge_search"), "did not complete"),
    (AgentStep(name="Other", status="done", detail="tool=other"), "Unexpected tools"),
    (AgentStep(name="Unclear", status="done", detail="some prose mentions tool=knowledge_search"),
     "no recognizable tool identity"),
])
def test_correct_answer_does_not_override_tool_constraints(step, reason):
    case = arithmetic_case(expected_answers=["4"], expected_tools=["knowledge_search"])
    result = AgentEvaluator().evaluate(case, answer(steps=[] if step is None else [step]))
    assert result.status == "failed"
    assert any(reason in item for item in result.details["reasons"])


def test_extra_tool_is_penalized_even_if_expected_tool_also_ran():
    steps = [AgentStep(name=name, status="done", detail=f"tool={name}") for name in ["a", "a", "b"]]
    assert tool_usage_accuracy(answer(steps=steps), ["a", "a"]) == 0.5
    assert tool_usage_accuracy(answer(), []) == 1.0


def test_explicit_service_error_is_rejected_even_as_a_reference():
    text = "Executor failed: unavailable"
    result = AgentEvaluator().evaluate(arithmetic_case(expected_answers=[text]), answer(text))
    assert result.status == "failed"


def test_legitimate_error_explanation_is_not_blacklisted():
    text = "A ValueError exception indicates an invalid value."
    result = AgentEvaluator().evaluate(arithmetic_case(expected_answers=[text]), answer(text))
    assert result.success is True


def test_failed_task_memory_is_not_rescued_by_a_correct_answer():
    result = AgentEvaluator().evaluate(
        arithmetic_case(expected_answers=["4"]), answer(), SimpleNamespace(status="failed")
    )
    assert result.status == "failed"


def test_registered_verifier_can_check_structured_output():
    def verify_total(case, response):
        payload = json.loads(response.result)
        return VerificationResult(payload == {"total": 4}, "Checked the complete JSON result.")

    evaluator = AgentEvaluator({"total": verify_total})
    case = arithmetic_case(verifier="total")
    assert evaluator.evaluate(case, answer('{"total": 4}')).status == "passed"
    assert evaluator.evaluate(case, answer('{"total": 5}')).status == "failed"
    assert evaluator.evaluate(case, answer('{"total": 4, "unexpected": 1}')).status == "failed"


def test_verifier_can_abstain_when_evidence_is_missing():
    evaluator = AgentEvaluator({"needs_sources": lambda c, r: VerificationResult(None, "No source evidence.")})
    result = evaluator.evaluate(arithmetic_case(verifier="needs_sources"), answer())
    assert result.status == "unverified"
    assert result.details["verification"] is None


@pytest.mark.parametrize("bad_result", [True, "passed", {"passed": True}])
def test_verifier_must_return_a_typed_explained_result(bad_result):
    evaluator = AgentEvaluator({"bad": lambda c, r: bad_result})
    result = evaluator.evaluate(arithmetic_case(verifier="bad"), answer())
    assert result.status == "error"
    assert "TypeError" in result.details["reasons"][0]


def test_verifier_errors_are_distinguished_from_wrong_answers():
    def broken(case, response):
        raise RuntimeError("broken checker")

    evaluator = AgentEvaluator({"broken": broken})
    for name in ("broken", "unregistered"):
        result = evaluator.evaluate(arithmetic_case(verifier=name), answer())
        assert result.status == "error"
        assert not result.success
        assert result.score == 0.0


@pytest.mark.parametrize("bad", [1, "true", []])
def test_verification_result_does_not_accept_truthy_non_booleans(bad):
    with pytest.raises(ValueError):
        VerificationResult(bad, "Checked")


@pytest.mark.parametrize("fields", [
    {"expected_tools": "knowledge_search"}, {"expected_keywords": [None]},
    {"expected_answers": [""]}, {"expected_features": None}, {"verifier": " "},
    {"expected_answers": ["4"], "verifier": "both"},
])
def test_malformed_case_cannot_silently_relax_criteria(fields):
    with pytest.raises(ValueError):
        arithmetic_case(**fields)


@pytest.mark.parametrize("payload", [
    {}, [1], [{"id": "x", "name": "n"}],
    [{"id": "", "name": "n", "input_task": "task"}],
    [{"id": 123, "name": "n", "input_task": "task"}],
    [{"id": "x", "name": "n", "input_task": "task", "expected_answer": "typo"}],
])
def test_invalid_case_files_fail_with_a_clear_error(tmp_path, payload):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_cases(path)


def test_duplicate_case_ids_are_rejected(tmp_path):
    case = {"id": "same", "name": "name", "input_task": "task"}
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([case, case]), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        load_cases(path)


def test_keyword_diagnostics_handle_case_chinese_and_duplicate_terms():
    assert keyword_coverage("SQL sql 注入防护", ["SQL", "sql", "注入"]) == 1.0
    assert keyword_coverage("anything", []) == 0.0


@pytest.mark.parametrize("count", [None, "zero", -1, float("nan"), True])
def test_invalid_retry_history_does_not_get_free_credit(count):
    assert retry_efficiency(SimpleNamespace(retry_count=count)) == 0.0


def test_report_counts_errors_and_unverified_cases_in_the_denominator():
    results = [
        EvaluationResult(
            case_id=status, success=status == "passed", score=100.0 if status == "passed" else 0.0,
            metrics={"task_success_rate": float(status == "passed")}, status=status,
            details={"reasons": ["Evidence checked."]},
        )
        for status in ("passed", "failed", "unverified", "error")
    ]
    report = EvaluationReport(results)
    payload = json.loads(json.dumps(report.to_dict(), allow_nan=False))
    assert payload["success_rate"] == 0.25
    assert payload["average_score"] == 25.0
    assert payload["counts"] == {"passed": 1, "failed": 1, "unverified": 1, "error": 1}
    markdown = report.to_markdown()
    assert "Success Rate: 25%" in markdown
    assert "UNVERIFIED" in markdown and "ERROR" in markdown
    assert "Evidence checked." in markdown


def test_empty_report_is_defined():
    report = EvaluationReport([])
    assert report.to_dict()["success_rate"] == 0.0
    assert "Total Cases: 0" in report.to_markdown()


def test_result_rejects_contradictory_status_and_nonfinite_score():
    with pytest.raises(ValueError, match="agree"):
        EvaluationResult("x", True, 100.0, {}, status="failed")
    with pytest.raises(ValueError, match="finite"):
        EvaluationResult("x", False, float("nan"), {})
