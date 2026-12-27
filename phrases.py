"""Phrase quiz: fill in the tense that fits the sentence.

Phrases live in phrases.csv (category, phrase, verb, answer, reason).
Each phrase needs exactly one [...] where the answer goes.

Check the CSV after editing it with:
    python phrases.py
"""

import csv
from pathlib import Path
from random import choice

from ezquiz import Q

from conjugation_utils import conjugate
from verb_data import ALL_VERBS, PERSONS, TENSES

PHRASES_PATH = Path(__file__).parent / "phrases.csv"


def load_phrases() -> dict[str, list[dict[str, str]]]:
    """Load the phrases from the CSV, grouped by category."""
    categories: dict[str, list[dict[str, str]]] = {}
    with PHRASES_PATH.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            categories.setdefault(row["category"], []).append(row)
    return categories


def create_phrase_question(category: str, rows: list[dict[str, str]]) -> Q:
    """Create a Q object that asks the phrases of one category."""
    by_phrase = {row["phrase"]: row for row in rows}
    last = None

    def get_seed():
        """Randomly select a phrase, avoiding immediate repeats."""
        nonlocal last
        last = choice([p for p in by_phrase if p != last] or list(by_phrase))
        return last

    def ask(seed):
        verb = by_phrase[seed]["verb"]
        return {
            "text": seed.replace("[...]", f"({verb}) [...]"),
            "type": "fill",
            "context": category.capitalize(),
        }

    def explain(seed):
        row = by_phrase[seed]
        return {"type": "text", "value": f"{row['answer']} - {row['reason']}"}

    return Q[str](
        get_seed=get_seed,
        ask=ask,
        correct=lambda seed: by_phrase[seed]["answer"],
        check=lambda correct, submitted: correct.lower() == submitted.lower().strip(),
        explain=explain,
    )


def create_phrase_questions() -> dict[str, Q]:
    """Create one Q object per phrase category."""
    return {
        category: create_phrase_question(category, rows)
        for category, rows in load_phrases().items()
    }


def find_problems() -> list[str]:
    """Find mistakes in the CSV.

    Answers are only checked against conjugate() for verbs in verb_data.py.
    """
    problems = []
    seen = set()
    for rows in load_phrases().values():
        for row in rows:
            phrase, verb, answer = row["phrase"], row["verb"], row["answer"]
            if not all(row.values()) or None in row:
                problems.append(f"Missing or extra column: {phrase}")
            if phrase.count("[...]") != 1:
                problems.append(f"Needs exactly one [...]: {phrase}")
            if phrase in seen:
                problems.append(f"Duplicate: {phrase}")
            seen.add(phrase)
            # Impersonal "hay" forms match the third person outside the present
            if verb in ALL_VERBS and answer not in {
                conjugate(verb, t, p) for t in TENSES for p in PERSONS
            }:
                problems.append(f"'{answer}' is not a known form of {verb}: {phrase}")
    return problems


if __name__ == "__main__":
    found = find_problems()
    print("\n".join(found) or "phrases.csv looks good")
    raise SystemExit(bool(found))
