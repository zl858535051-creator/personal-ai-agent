import math
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvaluationCase:
    id: str
    name: str
    input_task: str
    expected_tools: list[str] = field(default_factory=list)
    expected_keywords: list[str] = field(default_factory=list)
    expected_features: list[str] = field(default_factory=list)
    expected_answers: list[str] = field(default_factory=list)
    verifier: str | None = None

    def __post_init__(self) -> None:
        for name in ("id", "name", "input_task"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string.")
            object.__setattr__(self, name, value.strip())
        for name in ("expected_tools", "expected_keywords", "expected_features", "expected_answers"):
            values = getattr(self, name)
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise ValueError(f"{name} must be a list of non-empty strings.")
            object.__setattr__(self, name, list(dict.fromkeys(value.strip() for value in values)))
        if self.verifier is not None:
            if not isinstance(self.verifier, str) or not self.verifier.strip():
                raise ValueError("verifier must be a non-empty registered name.")
            object.__setattr__(self, "verifier", self.verifier.strip())
        if self.expected_answers and self.verifier:
            raise ValueError("Choose expected_answers or a verifier, not both.")

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EvaluationCase":
        if not isinstance(payload, dict):
            raise ValueError("Each evaluation case must be an object.")
        required = {"id", "name", "input_task"}
        allowed = required | {
            "expected_tools", "expected_keywords", "expected_features", "expected_answers", "verifier"
        }
        if required - payload.keys():
            raise ValueError(f"Missing case fields: {', '.join(sorted(required - payload.keys()))}")
        if payload.keys() - allowed:
            raise ValueError(f"Unknown case fields: {', '.join(sorted(payload.keys() - allowed))}")
        return cls(**payload)


@dataclass(frozen=True)
class VerificationResult:
    """Independent answer check: True, False, or None when evidence is insufficient."""

    passed: bool | None
    reason: str

    def __post_init__(self) -> None:
        if self.passed is not None and type(self.passed) is not bool:
            raise ValueError("passed must be True, False, or None.")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("A verifier must explain its decision.")


@dataclass(frozen=True)
class EvaluationResult:
    case_id: str
    success: bool
    score: float
    metrics: dict[str, float]
    details: dict[str, Any] = field(default_factory=dict)
    status: str | None = None

    def __post_init__(self) -> None:
        if self.status is None:
            object.__setattr__(self, "status", "passed" if self.success else "failed")
        if self.status not in {"passed", "failed", "unverified", "error"}:
            raise ValueError("Invalid evaluation status.")
        if self.success != (self.status == "passed"):
            raise ValueError("success must agree with status.")
        if not math.isfinite(self.score) or not 0 <= self.score <= 100:
            raise ValueError("score must be finite and between 0 and 100.")


@dataclass(frozen=True)
class EvaluationReport:
    results: list[EvaluationResult]

    def to_dict(self) -> dict[str, Any]:
        total = len(self.results)
        counts = {
            status: sum(result.status == status for result in self.results)
            for status in ("passed", "failed", "unverified", "error")
        }
        return {
            "total_cases": total,
            "counts": counts,
            "success_rate": counts["passed"] / total if total else 0.0,
            "average_score": sum(result.score for result in self.results) / total if total else 0.0,
            "metrics": self._metric_summary(),
            "results": [asdict(result) for result in self.results],
        }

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
            "Only independently verified answers can pass. Missing verification is UNVERIFIED.",
            "Success rate includes all cases, including errors and unverified cases.",
            "Keyword, reflection, and retry metrics are diagnostic only.",
            "",
            "## Status Counts",
            "",
            *[f"- {status.upper()}: {count}" for status, count in self.to_dict()["counts"].items()],
            "",
            "## Metrics Summary",
            "",
        ]
        for name, value in metric_summary.items():
            lines.append(f"- {name}: {value:.0%}")
        lines.extend(["", "## Cases", ""])
        for result in self.results:
            lines.append(f"- {_inline(result.case_id)}: {result.status.upper()}, score={result.score:.1f}")
            for reason in result.details.get("reasons", []):
                lines.append(f"  - {_inline(str(reason))}")
        return "\n".join(lines)

    def _metric_summary(self) -> dict[str, float]:
        if not self.results:
            return {}
        metric_names = sorted({name for result in self.results for name in result.metrics})
        return {
            name: sum(result.metrics.get(name, 0.0) for result in self.results) / len(self.results)
            for name in metric_names
        }


def _inline(text: str) -> str:
    return " ".join(text.split()).replace("<", "&lt;").replace(">", "&gt;")
