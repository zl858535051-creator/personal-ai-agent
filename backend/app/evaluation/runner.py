import json
from pathlib import Path
from typing import Iterable

from sqlalchemy.orm import Session

from app.evaluation.evaluator import AgentEvaluator
from app.evaluation.models import EvaluationCase, EvaluationReport, EvaluationResult
from app.memory import get_default_memory_manager
from app.schemas.agent import AgentRunRequest
from app.services.agent_service import AgentService


class EvaluationRunner:
    """Runs evaluation cases against AgentService and scores the responses."""

    def __init__(
        self,
        db: Session,
        evaluator: AgentEvaluator | None = None,
    ) -> None:
        self.db = db
        self.evaluator = evaluator or AgentEvaluator()

    async def run_cases(self, cases: Iterable[EvaluationCase]) -> list[EvaluationResult]:
        results: list[EvaluationResult] = []
        memory_manager = get_default_memory_manager()
        for case in cases:
            response = await AgentService(self.db).run(AgentRunRequest(task=case.input_task))
            task_memory = memory_manager.get_task(str(response.task_id))
            results.append(self.evaluator.evaluate(case, response, task_memory=task_memory))
        return results

    async def run_from_file(self, path: Path) -> list[EvaluationResult]:
        return await self.run_cases(load_cases(path))

    def build_report(self, results: list[EvaluationResult]) -> EvaluationReport:
        return EvaluationReport(results=results)


def load_cases(path: Path) -> list[EvaluationCase]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("Evaluation cases file must contain a JSON list.")
    return [EvaluationCase.from_dict(item) for item in payload]

