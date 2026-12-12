"""Build the exhaustive tag-cylinder catalog shipped with the lottery domain.

A cylinder for a round of ``n`` entries (``n`` is 4 or 6) has exactly twelve
numbered tags.  Every tag carries exactly ``n/2`` distinct entries, and every
entry appears on exactly six tags (so the twelve tags hold ``12 * n/2 = 6n``
slots and each of the ``n`` entries fills six of them).

The feasible cylinders are finite: each tag is one of the ``C(n, n/2)``
half-size subsets (6 types for n=4, 20 for n=6).  This script enumerates
every feasible multiplicity vector over those types and records, per
cylinder, the exact worst-case average editor loss numerator

    L_num(D) = max_E sum_{t=1..12} (2 * |T_t cap E| - |E|)^2

(the reported count is forced to be ``2 * k`` where ``k`` is the number of
misprints found on the drawn tag; the twelve-draw average then equals the
true count for every error set E).  The shipped JSON is loaded lazily by
``service.domain.lottery``; runtime requests only scan this small catalog.

Run with the project interpreter:

    python3 -I scripts/build_cylinder_catalog.py
"""
from __future__ import annotations

import json
from itertools import combinations
from pathlib import Path

TAG_COUNT = 12
ENTRY_OCCURRENCES = 6
DATA_PATH = Path(__file__).resolve().parents[1] / "service" / "domain" / "data" / "cylinder_catalog.json"


def loss_numerator(n, types, counts):
    """Exact sum of squared report deviations over all twelve draws.

    Uses the complement symmetry R(E) = R(E^c) and the pair-co-occurrence
    formula so only r=1,2,3 error sets need consideration.  The test suite
    cross-checks this against a direct enumeration of all 2**n error sets.
    """
    pair_list = list(combinations(range(n), 2))
    triple_list = list(combinations(range(n), 3)) if n == 6 else ()
    co = [[0] * n for _ in range(n)]
    for j, count in enumerate(counts):
        if not count:
            continue
        for a, b in combinations(types[j], 2):
            co[a][b] += count
            co[b][a] += count
    # r=1 error sets always give numerator 12 (one draw reports 0, six report 2,
    # six report... for a singleton the six containing tags report 2 and the
    # other six report 0: each deviation is +/-1, squared sum is 12).
    worst = 12
    max_pair = max(co[a][b] for a, b in pair_list)
    worst = max(worst, 8 * max_pair)  # r=2 (and complement r=n-2)
    for triple in triple_list:  # r=3 (self-complement only for n=6)
        pair_sum = sum(co[a][b] for a, b in combinations(triple, 2))
        worst = max(worst, 8 * pair_sum - 36)
    if n == 4:  # r=3 is the complement of a singleton -> numerator 12
        worst = max(worst, 12)
    return worst


def enumerate_size(n):
    tag_size = n // 2
    types = list(combinations(range(n), tag_size))
    type_count = len(types)
    counts = [0] * type_count
    residual = [ENTRY_OCCURRENCES] * n
    designs = []

    def emit():
        encoded = 0
        for j, count in enumerate(counts):
            # A type can be repeated at most ENTRY_OCCURRENCES times because
            # each of its members needs exactly six appearances.
            encoded |= count << (3 * j)
        designs.append((encoded, loss_numerator(n, types, counts)))

    def recurse(type_index, slots_left):
        if type_index == type_count:
            if slots_left == 0 and all(degree == 0 for degree in residual):
                emit()
            return
        members = types[type_index]
        upper = min(slots_left, min(residual[i] for i in members))
        for count in range(upper + 1):
            for i in members:
                residual[i] -= count
            counts[type_index] = count
            remaining_slots = slots_left - count
            # Invariant: residual degree sum == tag_size * remaining_slots.
            if all(0 <= residual[i] <= remaining_slots for i in range(n)):
                recurse(type_index + 1, remaining_slots)
            for i in members:
                residual[i] += count
        counts[type_index] = 0

    recurse(0, TAG_COUNT)
    designs.sort(key=lambda item: item[0])
    return [tuple("".join(str(i) for i in tag) for tag in types), designs]


def main():
    catalog = {
        "schema": "yangyang-lottery-cylinder-catalog/1",
        "tag_count": TAG_COUNT,
        "entry_occurrences": ENTRY_OCCURRENCES,
        "tag_size_divisor": 2,
        "sizes": {},
    }
    for n in (4, 6):
        type_strings, designs = enumerate_size(n)
        catalog["sizes"][str(n)] = {
            "tag_size": n // 2,
            "types": type_strings,
            "designs": designs,
        }
        print(f"n={n}: {len(designs)} feasible cylinders")
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(catalog, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print(f"wrote {DATA_PATH} ({DATA_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
