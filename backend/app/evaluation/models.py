from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvaluationCase:
    id: str
    name: str
    input_task: str
    expected_tools: list[str] = field(default_factory=list)
    expected_keywords: list[str] = field(default_factory=list)
    expected_features: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EvaluationCase":
        return cls(
            id=str(payload["id"]),
            name=str(payload["name"]),
            input_task=str(payload["input_task"]),
            expected_tools=list(payload.get("expected_tools", [])),
            expected_keywords=list(payload.get("expected_keywords", [])),
            expected_features=list(payload.get("expected_features", [])),
        )


@dataclass(frozen=True)
class EvaluationResult:
    case_id: str
    success: bool
    score: float
    metrics: dict[str, float]
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvaluationReport:
    results: list[EvaluationResult]

    def to_markdown(self) -> str:
        total = len(self.results)
        success_count = sum(1 for result in self.results if result.success)
        success_rate = (success_count / total) if total else 0.0
        average_score = sum(result.score for result in self.results) / total if total else 0.0
        metric_summary = self._metric_summary()

        lines = [
            "# Agent Evaluation Report",
            "",
            f"Total Cases: {total}",
            f"Success Rate: {success_rate:.0%}",
            f"Average Score: {average_score:.1f}",
            "",
            "## Metrics Summary",
            "",
        ]
        for name, value in metric_summary.items():
            lines.append(f"- {name}: {value:.0%}")
        lines.extend(["", "## Cases", ""])
        for result in self.results:
            status = "PASS" if result.success else "FAIL"
            lines.append(f"- {result.case_id}: {status}, score={result.score:.1f}")
        return "\n".join(lines)

    def _metric_summary(self) -> dict[str, float]:
        if not self.results:
            return {}
        metric_names = sorted({name for result in self.results for name in result.metrics})
        return {
            name: sum(result.metrics.get(name, 0.0) for result in self.results) / len(self.results)
            for name in metric_names
        }

