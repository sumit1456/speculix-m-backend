from fractions import Fraction

import pytest

from app.scoring import (
    Attempt, game_score, letter_grade, overall, proficiency, rank_students,
    report_proficiency,
)


def test_original_card():
    assert report_proficiency([86, 72, 58, 81, 68, 49, 34]) == (64, "Proficient")
    assert report_proficiency([79] * 3 + [80] * 4) == (80, "Advanced")
    with pytest.raises(ValueError):
        report_proficiency([85] * 8)


def test_bands_and_grades():
    assert [proficiency(i) for i in (39, 40, 60, 80)] == [
        "Emerging", "Developing", "Proficient", "Advanced"]
    assert [letter_grade(i) for i in (29, 30, 40, 50, 60, 70, 80, 90, 100)] == [
        "E", "D", "C", "C+", "B", "B+", "A", "A+", "A+"]


def test_time_penalty():
    assert game_score(Attempt(0, 0), 100) == 0
    assert game_score(Attempt(100, 0), 100) == 100
    assert game_score(Attempt(100, 200), 100) == 90
    assert game_score(Attempt(80, 50), 100, 20) == 72
    assert game_score(Attempt(80, 50), 100, 0) == 80


def test_normalized_and_weighted():
    result = overall({1: Attempt(100, 150000), 6: Attempt(80, 60000)}, {1: 1, 6: 3})
    assert result.accuracy == 85
    assert result.competition == Fraction("80.75")
    assert result.elapsed_ms == 210000


def test_one_millisecond_and_exact_ties():
    cohort = {key: {1: Attempt(100, time)} for key, time in
              [('A', 120457), ('C', 120456), ('B', 120456)]}
    rows = rank_students(cohort, {1: 1})
    assert [(r.rank, r.student_id) for r in rows] == [(1, 'B'), (2, 'C'), (3, 'A')]
    assert rows[0].result == rows[1].result
    assert rows[0].result.competition == Fraction("95.9848")
    assert rows[1].result.competition - rows[2].result.competition == Fraction(1, 30000)


def test_accuracy_then_elapsed_break_equal_scores():
    cohort = {'A': {1: Attempt(90, 0)}, 'B': {1: Attempt(100, 300001)},
              'C': {1: Attempt(100, 300000)}}
    assert [r.student_id for r in rank_students(cohort, {1: 1})] == ['C', 'B', 'A']


@pytest.mark.parametrize('score,time', [(101, 0), (-1, 0), (80, -1), (True, 10), (1, 0.5)])
def test_invalid_attempt(score, time):
    with pytest.raises(ValueError):
        Attempt(score, time)


@pytest.mark.parametrize('weights', [{}, {1: 0}, {1: 1, 2: 1}, {1: -1}])
def test_invalid_or_missing_levels(weights):
    with pytest.raises(ValueError):
        overall({1: Attempt(90, 100)}, weights)
