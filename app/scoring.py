"""Pure scoring helpers. Report skills and timed game results are separate inputs."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

# Level numbers in the eight-game build. Callers supply only genuinely scored games.
LIMITS_MS = {
    1: 300_000, 2: 290_000, 3: 300_000, 4: 300_000,
    5: 480_000, 6: 120_000, 7: 480_000, 8: 600_000,
}


def _integer(value: int, minimum: int, label: str) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")


def _check_score(value: int | Fraction) -> None:
    if type(value) not in (int, Fraction) or not 0 <= value <= 100:
        raise ValueError("Score must be between 0 and 100")


def proficiency(score: int | Fraction) -> str:
    _check_score(score)
    if score >= 80:
        return "Advanced"
    if score >= 60:
        return "Proficient"
    if score >= 40:
        return "Developing"
    return "Emerging"


def letter_grade(score: int | Fraction) -> str:
    """Optional academic grade for raw accuracy, independent of leaderboard speed."""
    _check_score(score)
    for threshold, grade in ((90, "A+"), (80, "A"), (70, "B+"), (60, "B"),
                             (50, "C+"), (40, "C"), (30, "D")):
        if score >= threshold:
            return grade
    return "E"


def report_proficiency(skills: Sequence[int]) -> tuple[int, str]:
    """Match the seven-skill card's whole-number mean and band exactly."""
    if len(skills) != 7:
        raise ValueError("The report requires seven skill scores")
    for score in skills:
        _integer(score, 0, "Skill score")
        _check_score(score)
    overall = (sum(skills) + 3) // 7
    return overall, proficiency(overall)


@dataclass(frozen=True)
class Attempt:
    accuracy: int
    elapsed_ms: int

    def __post_init__(self):
        _integer(self.accuracy, 0, "Accuracy")
        _check_score(self.accuracy)
        _integer(self.elapsed_ms, 0, "Elapsed milliseconds")


def game_score(attempt: Attempt, limit_ms: int, speed_percent: int = 10) -> Fraction:
    """Apply a time penalty up to speed_percent of accuracy, with no rounding."""
    _integer(limit_ms, 1, "Game limit")
    _integer(speed_percent, 0, "Speed percentage")
    _check_score(speed_percent)
    used = min(attempt.elapsed_ms, limit_ms)
    return attempt.accuracy * (1 - Fraction(speed_percent * used, 100 * limit_ms))


@dataclass(frozen=True)
class Result:
    competition: Fraction
    accuracy: Fraction
    elapsed_ms: int


def overall(attempts: Mapping[int, Attempt], weights: Mapping[int, int],
            speed_percent: int = 10) -> Result:
    """Weights define the required levels. Use 1 per level for equal weighting."""
    if not weights or attempts.keys() != weights.keys():
        raise ValueError("Provide one attempt per required level")
    accuracy = elapsed = 0
    competition = Fraction()
    for level, weight in weights.items():
        _integer(level, 1, "Level")
        if level not in LIMITS_MS:
            raise ValueError(f"Unknown level {level}")
        _integer(weight, 1, "Weight")
        attempt = attempts[level]
        competition += weight * game_score(attempt, LIMITS_MS[level], speed_percent)
        accuracy += weight * attempt.accuracy
        elapsed += attempt.elapsed_ms
    total = sum(weights.values())
    return Result(competition / total, Fraction(accuracy, total), elapsed)


@dataclass(frozen=True)
class Standing:
    rank: int
    student_id: str
    result: Result


def rank_students(cohort: Mapping[str, Mapping[int, Attempt]], weights: Mapping[int, int],
                  speed_percent: int = 10) -> list[Standing]:
    """Rank one competition. Unique IDs only determine order for exact ties."""
    results = []
    for student_id, attempts in cohort.items():
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValueError("A unique nonempty student ID is required")
        results.append((student_id, overall(attempts, weights, speed_percent)))
    results.sort(key=lambda item: (
        -item[1].competition, -item[1].accuracy, item[1].elapsed_ms, item[0]
    ))
    return [Standing(rank, student_id, result)
            for rank, (student_id, result) in enumerate(results, 1)]
