from abc import ABC, abstractmethod

from app.evaluation.models import EvaluationCase, EvaluationResult
from app.schemas.agent import AgentRunResponse


class EvaluationBase(ABC):
    """Base evaluator interface for future evaluation strategies."""

    @abstractmethod
    def evaluate(
        self,
        case: EvaluationCase,
        response: AgentRunResponse,
        task_memory: object | None = None,
    ) -> EvaluationResult:
        raise NotImplementedError

