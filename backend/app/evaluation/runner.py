import asyncio
import json
import math
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy.orm import Session

from app.evaluation.base import EvaluationBase
from app.evaluation.evaluator import AgentEvaluator
from app.evaluation.models import EvaluationCase, EvaluationReport, EvaluationResult
from app.memory import MemoryManager
from app.schemas.agent import AgentRunRequest
from app.services.agent_service import AgentService


class EvaluationRunner:
    """Sequential cases with private memory and rolled-back database writes."""

    def __init__(
        self, db: Session, evaluator: EvaluationBase | None = None, *, timeout_seconds: float = 60.0,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive.")
        self.db = db
        self.evaluator = evaluator or AgentEvaluator()
        self.timeout_seconds = timeout_seconds

    async def run_cases(self, cases: Iterable[EvaluationCase]) -> list[EvaluationResult]:
        cases = list(cases)
        _validate_unique_ids(cases)
        results: list[EvaluationResult] = []
        for case in cases:
            memory_manager = MemoryManager()
            try:
                with self._case_session() as session:
                    response = await asyncio.wait_for(
                        AgentService(session, memory_manager=memory_manager).run(
                            AgentRunRequest(task=case.input_task)
                        ),
                        timeout=self.timeout_seconds,
                    )
                    task_memory = memory_manager.get_task(str(response.task_id))
                    result = self.evaluator.evaluate(case, response, task_memory=task_memory)
            except Exception as exc:
                # Cancellation/SystemExit/KeyboardInterrupt are deliberately not swallowed.
                reason = (
                    f"Execution exceeded {self.timeout_seconds:g} seconds."
                    if isinstance(exc, TimeoutError)
                    else f"Execution error ({type(exc).__name__}): {exc}"
                )
                result = EvaluationResult(
                    case_id=case.id, success=False, score=0.0, status="error",
                    metrics={"task_success_rate": 0.0},
                    details={"case_name": case.name, "error_type": type(exc).__name__, "reasons": [reason]},
                )
            results.append(result)
        return results

    @contextmanager
    def _case_session(self) -> Generator[Session, None, None]:
        connection = self.db.connection()
        # sqlite3 legacy mode does not BEGIN for SELECT/SAVEPOINT. An explicit
        # transaction keeps AgentService.commit() from persisting evaluation rows.
        if connection.dialect.name == "sqlite":
            driver = connection.connection.driver_connection
            if not driver.in_transaction:
                connection.exec_driver_sql("BEGIN")
        sandbox = connection.begin_nested()
        try:
            with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
                yield session
        finally:
            sandbox.rollback()

    async def run_from_file(self, path: Path) -> list[EvaluationResult]:
        return await self.run_cases(load_cases(path))

    def build_report(self, results: list[EvaluationResult]) -> EvaluationReport:
        return EvaluationReport(results=results)


def load_cases(path: Path) -> list[EvaluationCase]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("Evaluation cases file must contain a JSON list.")
    cases = []
    for index, item in enumerate(payload, start=1):
        try:
            cases.append(EvaluationCase.from_dict(item))
        except ValueError as exc:
            raise ValueError(f"Invalid evaluation case #{index}: {exc}") from exc
    _validate_unique_ids(cases)
    return cases


def _validate_unique_ids(cases: list[EvaluationCase]) -> None:
    seen = set()
    for case in cases:
        if not isinstance(case, EvaluationCase):
            raise ValueError("All cases must be EvaluationCase instances.")
        if case.id in seen:
            raise ValueError(f"Duplicate evaluation case id: {case.id}")
        seen.add(case.id)
