from collections.abc import Callable, Mapping

from app.evaluation.base import EvaluationBase
from app.evaluation.metrics import (
    execution_failures, feature_coverage, keyword_coverage, reflection_score,
    retry_efficiency, successful_tools, task_success_rate, tool_name, tool_usage_accuracy,
)
from app.evaluation.models import EvaluationCase, EvaluationResult, VerificationResult
from app.schemas.agent import AgentRunResponse

Verifier = Callable[[EvaluationCase, AgentRunResponse], VerificationResult]


class AgentEvaluator(EvaluationBase):
    """Require an independent answer oracle plus satisfied execution constraints."""

    def __init__(self, verifiers: Mapping[str, Verifier] | None = None) -> None:
        self.verifiers = dict(verifiers or {})

    def evaluate(
        self,
        case: EvaluationCase,
        response: AgentRunResponse,
        task_memory: object | None = None,
    ) -> EvaluationResult:
        failures = execution_failures(response, task_memory)
        missing = set(case.expected_tools) - successful_tools(response)
        unexpected = successful_tools(response) - set(case.expected_tools)
        if missing:
            failures.append(f"Missing successful tools: {', '.join(sorted(missing))}.")
        if unexpected:
            failures.append(f"Unexpected tools: {', '.join(sorted(unexpected))}.")
        if any(step.status == "done" and not tool_name(step) for step in response.steps):
            failures.append("A completed step has no recognizable tool identity.")

        verification = VerificationResult(None, "No independent answer oracle is configured.")
        status = "failed" if failures else "unverified"
        reasons = list(failures)
        # Neither a verifier nor self-assessment can rescue a failed execution.
        if not failures:
            try:
                verification = self._verify(case, response)
            except Exception as exc:
                status = "error"
                reasons.append(f"Verifier error ({type(exc).__name__}): {exc}")
            else:
                status = (
                    "unverified" if verification.passed is None
                    else "passed" if verification.passed else "failed"
                )
                reasons.append(verification.reason)

        success = status == "passed"
        metrics = {
            "task_success_rate": task_success_rate(response, verified=success),
            "tool_usage_accuracy": tool_usage_accuracy(response, case.expected_tools),
            "keyword_coverage": keyword_coverage(response.result, case.expected_keywords),
            "expected_feature_coverage": feature_coverage(response.result, case.expected_features),
            "reflection_score": reflection_score(task_memory),
            "retry_efficiency": retry_efficiency(task_memory),
        }
        return EvaluationResult(
            case_id=case.id, success=success, score=100.0 if success else 0.0,
            metrics=metrics, status=status,
            details={
                "case_name": case.name,
                "task_type": response.task_type,
                "answer_preview": response.result[:240],
                "verification": verification.passed,
                "oracle": case.verifier or ("expected_answers" if case.expected_answers else None),
                "reasons": reasons,
            },
        )

    def _verify(self, case: EvaluationCase, response: AgentRunResponse) -> VerificationResult:
        if case.verifier:
            if case.verifier not in self.verifiers:
                raise ValueError(f"Verifier is not registered: {case.verifier}")
            result = self.verifiers[case.verifier](case, response)
            if not isinstance(result, VerificationResult):
                raise TypeError("Verifier must return VerificationResult, not a truthy value.")
            return result
        if case.expected_answers:
            # Only normalize whitespace; preserve case, signs, units and punctuation.
            answer = " ".join(response.result.split())
            passed = any(answer == " ".join(expected.split()) for expected in case.expected_answers)
            return VerificationResult(
                passed,
                "Answer matches an accepted reference." if passed
                else "Answer does not match any accepted reference.",
            )
        return VerificationResult(None, "No independent answer oracle is configured.")
