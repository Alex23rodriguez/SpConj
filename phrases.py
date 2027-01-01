"""Phrase quiz: fill in the tense that fits the sentence.

Phrases live in phrases.csv (category, phrase, verb, answer, reason).
Each phrase needs exactly one [...] where the answer goes.

The order of the questions comes from a round-robin schedule: every pair of
phrases is matched with every other one exactly once. The schedule is derived
from a seed, so the server keeps no state at all. The client sends the seed
and the id of the question it is answering, and the server derives the next
one from them.

Check the CSV after editing it with:
    python phrases.py
"""

import csv
from hashlib import blake2s
from pathlib import Path
from random import Random
from time import time
from uuid import uuid4

from ezquiz import Q

from conjugation_utils import conjugate
from verb_data import ALL_VERBS, PERSONS, TENSES

PHRASES_PATH = Path(__file__).parent / "phrases.csv"

# A seed is good for six hours. After that the client gets a new one and the
# walk starts again.
SEED_LIFETIME_SECONDS = 6 * 60 * 60

# The walks are derived from the seed, so they are cached to avoid rebuilding
# them on every request.
_WALK_CACHE: dict[str, list[int]] = {}
_WALK_CACHE_LIMIT = 32


def load_phrases() -> dict[str, list[dict[str, str]]]:
    """Load the phrases from the CSV, grouped by category."""
    categories: dict[str, list[dict[str, str]]] = {}
    with PHRASES_PATH.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            categories.setdefault(row["category"], []).append(row)
    return categories


def _round_robin(n: int) -> list[tuple[list[tuple[int, int]], int | None]]:
    """Build the round-robin schedule for n phrases.

    Returns a list of rounds. Each round is a list of pairs of slots that play
    each other, plus the slot that sits out (None when n is even). Across all
    the rounds, every pair of phrases meets exactly once.
    """
    # With an odd number of phrases a phantom is added to make the rounds
    # even, and the phrase that would play the phantom sits out that round.
    m = n if n % 2 == 0 else n + 1
    fixed = 0
    rot = list(range(1, m))
    rounds = []
    for r in range(m - 1):
        pairs = [(fixed, rot[r])]
        for i in range(1, m // 2):
            pairs.append((rot[(r - i) % (m - 1)], rot[(r + i) % (m - 1)]))
        real, bye = [], None
        for a, b in pairs:
            if a == n:
                bye = b
            elif b == n:
                bye = a
            else:
                real.append((a, b))
        rounds.append((real, bye))
    return rounds


def build_walk(n: int, seed: str) -> list[int]:
    """Derive the order of the questions from the seed.

    The seed decides which phrase sits in which slot of the schedule and in
    which order the rounds come. The result is the same for every client that
    uses the same seed, and it lists every phrase once per round.
    """
    cache_key = f"{seed}:{n}"
    cached = _WALK_CACHE.get(cache_key)
    if cached is not None:
        return cached

    rng = Random(seed)
    labels = list(range(n))
    rng.shuffle(labels)
    rounds = _round_robin(n)
    order = list(range(len(rounds)))
    rng.shuffle(order)

    walk: list[int] = []
    for r in order:
        pairs, bye = rounds[r]
        for a, b in pairs:
            walk.append(labels[a])
            walk.append(labels[b])
        if bye is not None:
            walk.append(labels[bye])

    _WALK_CACHE[cache_key] = walk
    while len(_WALK_CACHE) > _WALK_CACHE_LIMIT:
        _WALK_CACHE.pop(next(iter(_WALK_CACHE)))
    return walk


def _phrases_digest() -> str:
    """A short digest of the phrases, so a seed is dropped when they change."""
    return blake2s(PHRASES_PATH.read_bytes(), digest_size=6).hexdigest()


def new_seed() -> str:
    """Mint a seed.

    It holds the minute it was made in, a digest of the phrases and a random
    part, so two clients that start in the same minute still get their own
    walk.
    """
    minute = int(time()) // 60
    return f"{minute}:{_phrases_digest()}:{uuid4().hex[:8]}"


def seed_is_fresh(seed: str) -> bool:
    """Check that a seed is still usable."""
    try:
        minute, digest, _salt = seed.split(":")
        age = time() - int(minute) * 60
    except (AttributeError, ValueError):
        return False
    if digest != _phrases_digest():
        return False
    # A minute of slack, so a clock that is slightly off does not break it.
    return -60 <= age < SEED_LIFETIME_SECONDS


def create_phrase_question(category: str, rows: list[dict[str, str]]) -> Q:
    """Create a Q object that asks the phrases of one category.

    The questions follow a round-robin schedule, so every phrase is matched
    with every other one exactly once before the schedule repeats. The server
    holds nothing: the client sends back the seed and the id it is answering,
    and the next question is derived from them.

    Older versions of ezquiz do not pass the previous seed on, so the order
    is kept on the server for those. The walk is the same either way.
    """
    by_phrase = {row["phrase"]: row for row in rows}
    phrases = list(by_phrase)
    # The seed and the position of the last question, for the versions of
    # ezquiz that do not send the previous seed back.
    fallback: dict[str, tuple[str, int]] = {}

    def get_seed(previous=None):
        """Return the next phrase, given the seed and id of the previous one."""
        previous = previous if isinstance(previous, dict) else {}
        seed = previous.get("seed")
        ids = dict(previous.get("ids") or {})
        if isinstance(seed, str) and seed_is_fresh(seed):
            index = int(ids.get(category, 0))
        elif not hasattr(Q, "next_seed"):
            # ezquiz does not hand the previous seed back, so keep the
            # position here instead.
            seed, index = fallback.get(category, (new_seed(), 0))
        else:
            seed, index = new_seed(), 0
        ids[category] = index + 1
        if not hasattr(Q, "next_seed"):
            fallback[category] = (seed, index + 1)
        walk = build_walk(len(phrases), f"{seed}:{category}")
        phrase = phrases[walk[index % len(walk)]]
        return {
            "phrase": phrase,
            "seed": seed,
            "ids": ids,
            "category": category,
        }

    def ask(seed):
        row = by_phrase[seed["phrase"]]
        return {
            "text": row["phrase"].replace("[...]", f"({row['verb']}) [...]"),
            "type": "fill",
            "context": category.capitalize(),
        }

    def explain(seed):
        row = by_phrase[seed["phrase"]]
        return {"type": "text_diff", "value": row["reason"]}

    return Q[dict](
        get_seed=get_seed,
        ask=ask,
        correct=lambda seed: by_phrase[seed["phrase"]]["answer"],
        check=lambda correct, submitted: correct.lower() == submitted.lower().strip(),
        explain=explain,
    )


def create_phrase_questions() -> dict[str, Q]:
    """Create one Q object per phrase category."""
    return {
        category: create_phrase_question(category, rows)
        for category, rows in load_phrases().items()
    }


# Correct Spanish forms that the app's tables do not cover, because they use
# a reflexive pronoun attached to the verb or the vosotros form.
EXTRA_FORMS = {
    "comer": {"comí", "comiste", "comió", "comimos", "comisteis", "comieron", "comíais", "comía", "comías", "comíamos", "comíais", "comían"},
    "estar": {"esté", "estés", "esté", "estemos", "estéis", "estén"},
    "tener": {"tenga", "tengas", "tenga", "tengamos", "tengáis", "tengan"},
    "saber": {"sepa", "sepas", "sepa", "sepamos", "sepáis", "sepan"},
    "poder": {"pueda", "puedas", "pueda", "podamos", "podáis", "puedan"},
    "haber": {"haya", "hayas", "haya", "hayamos", "hayáis", "hayan"},
    "ir": {"vaya", "vayas", "vaya", "vayamos", "vayáis", "vayan"},
    "hacer": {"haga", "hagas", "haga", "hagamos", "hagáis", "hagan"},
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
            if verb in ALL_VERBS:
                known = {conjugate(verb, t, p) for t in TENSES for p in PERSONS}
                known |= EXTRA_FORMS.get(verb, set())
                if answer not in known:
                    problems.append(
                        f"'{answer}' is not a known form of {verb}: {phrase}"
                    )
    return problems


if __name__ == "__main__":
    found = find_problems()
    print("\n".join(found) or "phrases.csv looks good")
    raise SystemExit(bool(found))
