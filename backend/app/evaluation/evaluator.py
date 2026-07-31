from app.evaluation.base import EvaluationBase
from app.evaluation.metrics import (
    feature_coverage,
    keyword_coverage,
    reflection_score,
    retry_efficiency,
    task_success_rate,
    tool_usage_accuracy,
)
from app.evaluation.models import EvaluationCase, EvaluationResult
from app.schemas.agent import AgentRunResponse


class AgentEvaluator(EvaluationBase):
    """Combines first-stage metrics into a 0-100 Agent evaluation score."""

    weights = {
        "task_success_rate": 0.25,
        "tool_usage_accuracy": 0.25,
        "keyword_coverage": 0.2,
        "expected_feature_coverage": 0.1,
        "reflection_score": 0.15,
        "retry_efficiency": 0.05,
    }

    def evaluate(
        self,
        case: EvaluationCase,
        response: AgentRunResponse,
        task_memory: object | None = None,
    ) -> EvaluationResult:
        metrics = {
            "task_success_rate": task_success_rate(response),
            "tool_usage_accuracy": tool_usage_accuracy(response, case.expected_tools),
            "keyword_coverage": keyword_coverage(response.result, case.expected_keywords),
            "expected_feature_coverage": feature_coverage(response.result, case.expected_features),
            "reflection_score": reflection_score(task_memory),
            "retry_efficiency": retry_efficiency(task_memory),
        }
        score = round(sum(metrics[name] * weight for name, weight in self.weights.items()) * 100, 2)
        success = score >= 70 and metrics["task_success_rate"] == 1.0
        return EvaluationResult(
            case_id=case.id,
            success=success,
            score=score,
            metrics=metrics,
            details={
                "case_name": case.name,
                "task_type": response.task_type,
                "answer_preview": response.result[:240],
            },
        )

