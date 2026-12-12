"""Tag-cylinder lottery for auditing a restored codebook edition.

A round (一局) contains exactly four or six report entries.  The auditor
hands over one to six overlapping clue groups, each circling one or more
entries that may carry a misprint.  The service must settle a cylinder of
twelve numbered tags with these hard rules:

* every tag lists exactly half of the global entries (two for n=4, three for
  n=6), each entry at most once on a tag;
* every entry appears on exactly six of the twelve tags;
* the notary draws one tag uniformly (1/12 each);
* the report is a deterministic integer in 0..n that depends only on the
  number k of confirmed misprints on the drawn tag.

The degree rule makes ``report = 2*k`` the unique unbiased reporting rule:
for any true error set E, the twelve tags contain each error exactly six
times, so the average report is ``2 * (6|E|/12) = |E|``.

Two design objectives are optimized exhaustively over the complete catalog
of feasible cylinders (shipped as ``data/cylinder_catalog.json``):

* auditor side: maximize ``min_g #tags intersecting clue group g``;
* editor side: minimize the worst-case mean quadratic penalty
  ``max_E mean_t (report_t - |E|)^2`` (the published loss schedule
  1,4,9,16,25,36 for deviations 1..6 is exactly d**2).

The settled cylinder is the lexicographic optimum: the auditor's best
minimum coverage first, then the editor's best worst-case loss among the
coverage-optimal cylinders.  It is therefore Pareto efficient, and the
response also reports both standalone optima and the nondominated trade-off
frontier.  A reconfiguration that improves one side without hurting the
other is impossible for the returned selection.

Each cylinder is opened exactly once.  Draw, per-tag verification and the
resulting report are durable and readable back by cylinder id.  Entries
confirmed as misprinted are pinned to their immutable original identity
``(entity, edition/batch, revision)`` so serving reads stop citing that
original while historical lookup slips keep their captured evidence and a
new revision with identical text stays queryable.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from itertools import combinations
from pathlib import Path

from ..codec import encode
from ..errors import ServiceError
from . import intake, projection

TAG_COUNT = 12
ENTRY_OCCURRENCES = 6
ROUND_SIZES = (4, 6)
MAX_GROUPS = 6
MAX_PENALTY_DEVIATION = 6
PENALTY_SCHEDULE = {d: d * d for d in range(1, MAX_PENALTY_DEVIATION + 1)}

DATA_PATH = Path(__file__).resolve().parent / "data" / "cylinder_catalog.json"

_CATALOG: dict[int, dict] | None = None


# ---------------------------------------------------------------------------
# Pure combinatorial core
# ---------------------------------------------------------------------------

def token(value, field, max_length=80):
    """Accept a stable identifier (ASCII ids and the narrative 甲乙丙丁)."""
    if not isinstance(value, str) or not 1 <= len(value) <= max_length:
        raise ValueError(f"{field} must be a string of 1–{max_length} characters")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{field} contains control characters")
    return value


def new_id(prefix):
    return f"{prefix}-{secrets.token_hex(8)}"


def catalog():
    """Load and decode the exhaustive feasible-cylinder catalog once."""
    global _CATALOG
    if _CATALOG is None:
        raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        if raw.get("tag_count") != TAG_COUNT or raw.get("entry_occurrences") != ENTRY_OCCURRENCES:
            raise RuntimeError("cylinder catalog header is incompatible with the lottery rules")
        parsed: dict[int, dict] = {}
        for size_text, spec in raw["sizes"].items():
            n = int(size_text)
            types = [tuple(int(ch) for ch in type_text) for type_text in spec["types"]]
            masks = [sum(1 << i for i in tag_type) for tag_type in types]
            designs = []
            width = len(types)
            for code, loss_num in spec["designs"]:
                vec = tuple((code >> (3 * j)) & 7 for j in range(width))
                nonzero = tuple((masks[j], count) for j, count in enumerate(vec) if count)
                designs.append({"code": code, "loss_num": loss_num, "vec": vec, "nonzero": nonzero})
            parsed[n] = {"types": types, "masks": masks, "designs": designs}
        _CATALOG = parsed
    return _CATALOG


def report_for_found(found, n):
    """The forced unbiased estimator: every tag samples half the entries."""
    if type(found) is not int or not 0 <= found <= n // 2:
        raise ValueError("found count is outside the drawn tag size")
    return 2 * found


def brute_worst_loss(n, type_sequence, types):
    """Exact worst-case summed squared deviation over every true error set.

    Returns ``(summed_penalty, [error masks attaining it])``; the mean penalty
    is the sum divided by TAG_COUNT.
    """
    worst = -1
    worst_masks = []
    for error_mask in range(1 << n):
        true_count = error_mask.bit_count()
        total = 0
        for type_index in type_sequence:
            found = sum(1 for position in types[type_index] if (error_mask >> position) & 1)
            reported = 2 * found
            total += (reported - true_count) ** 2
        if total > worst:
            worst = total
            worst_masks = [error_mask]
        elif total == worst:
            worst_masks.append(error_mask)
    return worst, worst_masks


def _materialize(design, cat_spec):
    """Expand a multiplicity vector into the twelve numbered tag type indices."""
    sequence = []
    for type_index, count in enumerate(design["vec"]):
        sequence.extend([type_index] * count)
    if len(sequence) != TAG_COUNT:
        raise RuntimeError("catalog design does not contain twelve tags")
    return sequence


def plan_cylinder(entries, groups):
    """Compute the settled cylinder and both sides' optimum figures.

    ``entries`` is the normalized entry list (position order is the global
    order); ``groups`` is the normalized clue-group list with ``ids``.
    """
    n = len(entries)
    if n not in ROUND_SIZES:
        raise ValueError("a round contains exactly four or six entries")
    if not 1 <= len(groups) <= MAX_GROUPS:
        raise ValueError("provide one to six clue groups")
    id_to_position = {entry["id"]: position for position, entry in enumerate(entries)}
    group_masks = []
    for group in groups:
        mask = 0
        for entry_id in group["ids"]:
            mask |= 1 << id_to_position[entry_id]
        group_masks.append(mask)

    spec = catalog()[n]
    designs = spec["designs"]

    scored = []
    auditor_best = -1
    for index, design in enumerate(designs):
        coverage = []
        hardest = TAG_COUNT
        for group_mask in group_masks:
            hits = sum(count for tag_mask, count in design["nonzero"] if tag_mask & group_mask)
            coverage.append(hits)
            if hits < hardest:
                hardest = hits
        scored.append((hardest, design["loss_num"], index, coverage))
        if hardest > auditor_best:
            auditor_best = hardest

    # Settlement rule: auditor max-min coverage first, editor worst-loss
    # second, catalog order (encoded vector ascending) as deterministic tie-break.
    chosen_mu, chosen_loss, chosen_index, chosen_coverage = min(
        scored, key=lambda row: (-row[0], row[1], row[2])
    )
    editor_index = min(range(len(designs)), key=lambda i: (designs[i]["loss_num"], i))
    editor_design = designs[editor_index]

    chosen = designs[chosen_index]
    chosen_sequence = _materialize(chosen, spec)
    editor_sequence = _materialize(editor_design, spec)

    tags = []
    appearances = {entry["id"]: 0 for entry in entries}
    for number, type_index in enumerate(chosen_sequence, start=1):
        positions = list(spec["types"][type_index])
        tag_ids = [entries[p]["id"] for p in positions]
        for entry_id in tag_ids:
            appearances[entry_id] += 1
        tags.append({"number": number, "positions": positions, "ids": tag_ids})
    if any(count != ENTRY_OCCURRENCES for count in appearances.values()):
        raise RuntimeError("chosen cylinder violates the six-appearance rule")
    for tag in tags:
        if len(set(tag["ids"])) != len(tag["ids"]):
            raise RuntimeError("a tag repeats an entry")

    clue_groups = []
    for group, coverage_count in zip(groups, chosen_coverage):
        hit_numbers = [tag["number"] for tag in tags
                        if any(entry_id in group["ids"] for entry_id in tag["ids"])]
        clue_groups.append({
            "index": group["index"],
            "ids": list(group["ids"]),
            "coverage": coverage_count,
            "hit_tag_numbers": hit_numbers,
        })

    chosen_worst_num, chosen_worst_masks = brute_worst_loss(n, chosen_sequence, spec["types"])
    if chosen_worst_num != chosen["loss_num"]:
        raise RuntimeError("catalog loss figure disagrees with brute-force evaluation")
    editor_worst_num, editor_worst_masks = brute_worst_loss(n, editor_sequence, spec["types"])
    if editor_worst_num != editor_design["loss_num"]:
        raise RuntimeError("editor catalog loss figure disagrees with brute-force evaluation")

    def error_sets(masks):
        return [
            {"ids": [entries[p]["id"] for p in range(n) if (mask >> p) & 1],
             "true_count": mask.bit_count()}
            for mask in masks
        ]

    # Coverage -> best (minimum) loss at that coverage level, then the
    # nondominated Pareto frontier in (max coverage, min loss).
    best_loss_at_coverage: dict[int, int] = {}
    for coverage_value, loss_num, _index, _coverage in scored:
        previous = best_loss_at_coverage.get(coverage_value)
        if previous is None or loss_num < previous:
            best_loss_at_coverage[coverage_value] = loss_num
    frontier = []
    running_best_loss = None
    for coverage_value in sorted(best_loss_at_coverage, reverse=True):
        loss_num = best_loss_at_coverage[coverage_value]
        if running_best_loss is None or loss_num < running_best_loss:
            frontier.append({
                "min_group_coverage": coverage_value,
                "worst_loss_num": loss_num,
                "worst_mean_penalty": loss_num / TAG_COUNT,
            })
            running_best_loss = loss_num

    editor_coverage = []
    for group_mask in group_masks:
        editor_coverage.append(
            sum(count for tag_mask, count in editor_design["nonzero"] if tag_mask & group_mask)
        )
    editor_tags = []
    for number, type_index in enumerate(editor_sequence, start=1):
        positions = list(spec["types"][type_index])
        editor_tags.append({"number": number, "positions": positions,
                            "ids": [entries[p]["id"] for p in positions]})

    found_report = {str(k): report_for_found(k, n) for k in range(n // 2 + 1)}
    return {
        "n": n,
        "tag_count": TAG_COUNT,
        "tag_size": n // 2,
        "entry_occurrences": ENTRY_OCCURRENCES,
        "tags": tags,
        "entry_appearances": appearances,
        "clue_groups": clue_groups,
        "estimator": {
            "rule": "report_count = 2 * misprints_found_on_drawn_tag",
            "found_to_report": found_report,
            "unbiased": "each entry is on 6 of 12 tags, so the twelve reports average to the true count",
            "range": [0, n],
        },
        "objectives": {
            "selection_rule": (
                "lexicographic: maximize the minimum clue-group coverage, "
                "then minimize the worst-case mean squared-deviation penalty"
            ),
            "penalty_schedule": {str(d): PENALTY_SCHEDULE[d] for d in range(1, MAX_PENALTY_DEVIATION + 1)},
            "auditor": {
                "metric": "minimum_number_of_tags_hitting_a_clue_group",
                "best": auditor_best,
                "achieved": chosen_mu,
                "unit": "tags_out_of_12",
            },
            "editor": {
                "metric": "worst_case_mean_penalty_over_true_error_sets",
                "best_num": editor_design["loss_num"],
                "best_mean": editor_design["loss_num"] / TAG_COUNT,
                "achieved_num": chosen_worst_num,
                "achieved_mean": chosen_worst_num / TAG_COUNT,
                "denominator": TAG_COUNT,
                "worst_error_sets": error_sets(chosen_worst_masks),
            },
            "selected": {
                "catalog_index": chosen_index,
                "catalog_code": chosen["code"],
                "min_group_coverage": chosen_mu,
                "worst_loss_num": chosen_worst_num,
                "worst_mean_penalty": chosen_worst_num / TAG_COUNT,
            },
            "editor_optimal": {
                "catalog_index": editor_index,
                "catalog_code": editor_design["code"],
                "min_group_coverage_under_this_round": min(editor_coverage),
                "coverage_by_group": editor_coverage,
                "worst_loss_num": editor_worst_num,
                "worst_mean_penalty": editor_worst_num / TAG_COUNT,
                "worst_error_sets": error_sets(editor_worst_masks),
                "tags": editor_tags,
            },
            "pareto_frontier": frontier,
            "pareto_optimal": chosen_mu == auditor_best
            and chosen_worst_num == min(
                loss for coverage, loss in best_loss_at_coverage.items() if coverage == auditor_best
            ),
            "design_space_size": len(designs),
            "exhaustive_catalog": True,
        },
    }


# ---------------------------------------------------------------------------
# Input normalization and persistence
# ---------------------------------------------------------------------------

def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS lottery_round(
        round_id TEXT PRIMARY KEY,
        source_kind TEXT NOT NULL,
        source_generation INTEGER,
        source_scope TEXT,
        entries TEXT NOT NULL,
        groups TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS lottery_cylinder(
        cylinder_id TEXT PRIMARY KEY,
        round_id TEXT NOT NULL REFERENCES lottery_round(round_id),
        n INTEGER NOT NULL,
        tags TEXT NOT NULL,
        plan TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'configured',
        draw_source TEXT,
        drawn_tag INTEGER,
        verification TEXT,
        found_count INTEGER,
        report_count INTEGER,
        opened_at TEXT,
        verified_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) WITHOUT ROWID''')
    db.execute('CREATE INDEX IF NOT EXISTS lottery_cylinder_round ON lottery_cylinder(round_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS misprint_original(
        entity TEXT NOT NULL,
        edition TEXT NOT NULL,
        revision INTEGER NOT NULL,
        cylinder_id TEXT NOT NULL,
        tag_number INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(entity, edition, revision)
    ) WITHOUT ROWID''')


def _normalize_explicit_entries(raw):
    if not isinstance(raw, list) or not raw:
        raise ValueError("entries must be a non-empty list of four or six entries")
    entries = []
    seen = set()
    for position, item in enumerate(raw):
        if isinstance(item, str):
            item = {"id": item}
        if not isinstance(item, dict):
            raise ValueError("each entry must be an object with an id")
        entry_id = token(item.get("id"), "entry id")
        if entry_id in seen:
            raise ValueError(f"duplicate entry id {entry_id}")
        seen.add(entry_id)
        revision = item.get("revision", item.get("rev", 1))
        if type(revision) is not int or revision < 1:
            raise ValueError("entry revision must be a positive integer")
        edition = item.get("edition", item.get("batch", "manual"))
        if not isinstance(edition, str) or not edition.strip():
            edition = "manual"
        code = item.get("code") or entry_id
        if not isinstance(code, str):
            code = str(code)
        detail = item.get("record", item.get("detail"))
        if detail is not None and not isinstance(detail, dict):
            raise ValueError("entry record must be an object")
        entries.append({
            "position": position,
            "id": entry_id,
            "code": code,
            "edition": edition.strip(),
            "revision": revision,
            "detail": detail,
        })
    if len(entries) not in ROUND_SIZES:
        raise ValueError("a round has exactly four or six entries")
    return entries


def _entries_from_generation(db, data):
    number = projection.generation(db, data.get("generation"))
    scope = data.get("scope")
    if scope is not None:
        scope = intake.identifier(scope, "scope")
    latest_rows = projection.latest(db, number)
    rows = list(latest_rows.values())
    if scope is not None:
        rows = [row for row in rows if row["scope"] == scope]
    wanted = data.get("entry_ids")
    if wanted is not None:
        if not isinstance(wanted, list) or not wanted:
            raise ValueError("entry_ids must be a non-empty list")
        wanted_ids = [token(item, "entry_ids") for item in wanted]
        rows = [row for row in rows if row["entity"] in set(wanted_ids)]
        if len(rows) != len(set(wanted_ids)):
            raise ValueError("entry_ids reference entries absent from the selected generation")
    rows.sort(key=lambda row: row["entity"])
    entries = []
    for position, row in enumerate(rows):
        payload = json.loads(row["payload"]) if row["payload"] is not None else {}
        entries.append({
            "position": position,
            "id": row["entity"],
            "code": payload.get("code") if isinstance(payload, dict) else None or row["entity"],
            "edition": row["edition"],
            "revision": row["revision"],
            "evidence_revision": row["evidence_revision"],
            "detail": payload if isinstance(payload, dict) else None,
        })
    if len(entries) not in ROUND_SIZES:
        raise ServiceError(
            422, "round_size_mismatch",
            f"The selected version has {len(entries)} usable entries; a round needs exactly 4 or 6",
        )
    return entries, {"kind": "generation", "generation": number, "scope": scope}


def resolve_entries(db, data):
    if data.get("entries") is not None:
        return _normalize_explicit_entries(data["entries"]), {"kind": "explicit", "generation": None, "scope": None}
    if data.get("generation") is not None:
        return _entries_from_generation(db, data)
    raise ValueError("provide entries (4 or 6) or a published generation")


def normalize_groups(raw, entry_ids):
    if raw is None:
        raise ValueError("groups with one to six clue groups are required")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_GROUPS:
        raise ValueError("provide one to six clue groups")
    known = set(entry_ids)
    groups = []
    for index, group in enumerate(raw, start=1):
        if isinstance(group, dict):
            members = group.get("ids", group.get("entries", group.get("members")))
        else:
            members = group
        if not isinstance(members, list) or not members:
            raise ValueError(f"clue group {index} must circle one or more entries")
        ids = []
        for member in members:
            if isinstance(member, dict):
                member = member.get("id")
            entry_id = token(member, f"clue group {index} entry")
            if entry_id not in known:
                raise ValueError(f"clue group {index} references unknown entry {entry_id}")
            if entry_id not in ids:
                ids.append(entry_id)
        groups.append({"index": index, "ids": ids})
    return groups


def require_cylinder(db, cylinder_id):
    row = db.execute("SELECT * FROM lottery_cylinder WHERE cylinder_id=?", (cylinder_id,)).fetchone()
    if row is None:
        raise ServiceError(404, "cylinder_missing", "Tag cylinder was not found")
    return row


def cylinder_id_from(data):
    return token(data.get("cylinder") or data.get("cylinder_id")
                  or data.get("tube") or data.get("tube_id"), "cylinder")


def round_id_from(data, generated):
    return token(data.get("round") or data.get("round_id")
                 or data.get("session") or data.get("session_id") or generated, "round")


def _load_round(db, round_id):
    row = db.execute("SELECT * FROM lottery_round WHERE round_id=?", (round_id,)).fetchone()
    if row is None:
        raise ServiceError(404, "round_missing", "Lottery round was not found")
    return row


def assemble(db, cylinder_id):
    cylinder = require_cylinder(db, cylinder_id)
    round_row = _load_round(db, cylinder["round_id"])
    entries = json.loads(round_row["entries"])
    plan = json.loads(cylinder["plan"])
    objectives = plan["objectives"]
    source = {"kind": round_row["source_kind"],
              "generation": round_row["source_generation"],
              "scope": round_row["source_scope"]}
    source_commit = None
    if round_row["source_generation"] is not None:
        commit = db.execute(
            "SELECT generation,edition,from_generation,restored_from,reason,applied_at "
            "FROM import_commit WHERE generation=?", (round_row["source_generation"],)
        ).fetchone()
        if commit is not None:
            source_commit = dict(commit)
    view = {
        "cylinder_id": cylinder["cylinder_id"],
        "round_id": cylinder["round_id"],
        "status": cylinder["status"],
        "n": cylinder["n"],
        "tag_count": TAG_COUNT,
        "tag_size": cylinder["n"] // 2,
        "source": source,
        "source_commit": source_commit,
        "entries": entries,
        "clue_groups": plan["clue_groups"],
        "tags": plan["tags"],
        "entry_appearances": plan["entry_appearances"],
        "estimator": plan["estimator"],
        "objectives": objectives,
        # Flat figures for callers that address the two sides' results directly.
        "auditor_best": objectives["auditor"]["best"],
        "auditor_coverage": objectives["auditor"]["achieved"],
        "editor_best_penalty": objectives["editor"]["best_mean"],
        "editor_penalty": objectives["editor"]["achieved_mean"],
        "worst_mean_penalty": objectives["selected"]["worst_mean_penalty"],
        "created_at": cylinder["created_at"],
        "opened_at": cylinder["opened_at"],
        "verified_at": cylinder["verified_at"],
        "draw": None,
        "verification": None,
    }
    if cylinder["drawn_tag"] is not None:
        tag = next(tag for tag in plan["tags"] if tag["number"] == cylinder["drawn_tag"])
        by_id = {entry["id"]: entry for entry in entries}
        view["draw"] = {
            "tag_number": cylinder["drawn_tag"],
            "draw_source": cylinder["draw_source"],
            "uniform_probability": f"1/{TAG_COUNT}",
            "tag": {
                "number": tag["number"],
                "positions": tag["positions"],
                "ids": tag["ids"],
                "originals": [by_id[entry_id] for entry_id in tag["ids"]],
            },
        }
    if cylinder["verification"] is not None:
        view["verification"] = json.loads(cylinder["verification"])
    return view


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def configure(db, data):
    entries, source = resolve_entries(db, data)
    entry_ids = [entry["id"] for entry in entries]
    groups = normalize_groups(data.get("groups", data.get("clues")), entry_ids)

    round_id = round_id_from(data, new_id("round"))
    cylinder_id = token(data.get("cylinder") or data.get("cylinder_id")
                       or data.get("tube") or data.get("tube_id") or new_id("cyl"),
                       "cylinder")

    existing = db.execute("SELECT cylinder_id FROM lottery_cylinder WHERE cylinder_id=?",
                          (cylinder_id,)).fetchone()
    if existing is not None:
        return assemble(db, cylinder_id)
    if db.execute("SELECT 1 FROM lottery_round WHERE round_id=?", (round_id,)).fetchone():
        raise ServiceError(409, "round_conflict",
                           "This round already owns a cylinder; read it back or choose a new round id")

    plan = plan_cylinder(entries, groups)
    db.execute(
        "INSERT INTO lottery_round(round_id,source_kind,source_generation,source_scope,entries,groups) "
        "VALUES(?,?,?,?,?,?)",
        (round_id, source["kind"], source["generation"], source["scope"],
         encode(entries), encode(groups)),
    )
    db.execute(
        "INSERT INTO lottery_cylinder(cylinder_id,round_id,n,tags,plan,status) VALUES(?,?,?,?,?,'configured')",
        (cylinder_id, round_id, len(entries), encode(plan["tags"]), encode(plan)),
    )
    return assemble(db, cylinder_id)


def draw(db, data):
    cylinder_id = cylinder_id_from(data)
    cylinder = require_cylinder(db, cylinder_id)
    if cylinder["drawn_tag"] is not None:
        raise ServiceError(409, "cylinder_already_opened", "Each cylinder is opened exactly once")
    reported = data.get("tag_number", data.get("tag"))
    if reported is None:
        tag_number = secrets.randbelow(TAG_COUNT) + 1
        draw_source = "service_uniform"
    else:
        if type(reported) is not int or not 1 <= reported <= TAG_COUNT:
            raise ValueError("tag_number must be an integer between 1 and 12")
        tag_number = reported
        draw_source = "notary_reported"
    db.execute("UPDATE lottery_cylinder SET drawn_tag=?, draw_source=?, status='opened', "
               "opened_at=CURRENT_TIMESTAMP WHERE cylinder_id=?",
               (tag_number, draw_source, cylinder_id))
    return assemble(db, cylinder_id)


def _parse_verification(data, tag_ids):
    tag_set = set(tag_ids)
    structured_key = next((key for key in ("verifications", "results", "checks", "imprints")
                           if key in data), None)
    if structured_key is not None:
        raw = data[structured_key]
        pairs = []
        if isinstance(raw, dict):
            pairs = list(raw.items())
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    entry_id = item.get("id")
                    if "misprinted" in item:
                        value = item["misprinted"]
                    elif "misprint" in item:
                        value = item["misprint"]
                    elif "wrong" in item:
                        value = item["wrong"]
                    elif "error" in item:
                        value = item["error"]
                    elif "correct" in item:
                        value = not item["correct"]
                    elif "ok" in item:
                        value = not item["ok"]
                    else:
                        raise ValueError("verification item needs misprinted or ok")
                    pairs.append((entry_id, value))
                elif isinstance(item, str):
                    pairs.append((item, True))
                else:
                    raise ValueError("verification items must be objects or entry ids")
        else:
            raise ValueError("verifications must be a list or an id-to-boolean object")
        observed = {}
        for entry_id, value in pairs:
            entry_id = token(entry_id, "verified entry")
            if entry_id not in tag_set:
                raise ValueError(f"verified entry {entry_id} is not on the drawn tag")
            if type(value) is not bool:
                raise ValueError("misprinted flags must be JSON booleans")
            if entry_id in observed:
                raise ValueError(f"entry {entry_id} was verified twice on this tag")
            observed[entry_id] = value
        if set(observed) != tag_set:
            missing = sorted(tag_set - set(observed))
            raise ValueError(f"verification must cover every tag entry; missing {missing}")
        return [{"id": entry_id, "misprinted": observed[entry_id]} for entry_id in tag_ids]

    shorthand = data.get("misprinted_ids", data.get("misprint_ids",
                         data.get("errors", data.get("misprints", data.get("wrong_ids")))))
    if shorthand is not None:
        if not isinstance(shorthand, list) or not all(isinstance(item, str) for item in shorthand):
            raise ValueError("misprinted_ids must be a list of entry ids")
        bad = set()
        for entry_id in shorthand:
            entry_id = token(entry_id, "misprinted entry")
            if entry_id not in tag_set:
                raise ValueError(f"misprinted entry {entry_id} is not on the drawn tag")
            bad.add(entry_id)
        return [{"id": entry_id, "misprinted": entry_id in bad} for entry_id in tag_ids]

    raise ValueError("submit verifications for the drawn tag or misprinted_ids")


def verify(db, data):
    cylinder_id = cylinder_id_from(data)
    cylinder = require_cylinder(db, cylinder_id)
    if cylinder["drawn_tag"] is None:
        raise ServiceError(409, "cylinder_not_opened", "Draw a tag before returning verification")
    if cylinder["verification"] is not None:
        return assemble(db, cylinder_id)

    round_row = _load_round(db, cylinder["round_id"])
    entries = json.loads(round_row["entries"])
    by_id = {entry["id"]: entry for entry in entries}
    plan = json.loads(cylinder["plan"])
    tag = next(tag for tag in plan["tags"] if tag["number"] == cylinder["drawn_tag"])
    results = _parse_verification(data, tag["ids"])

    found = sum(1 for item in results if item["misprinted"])
    report_count = report_for_found(found, cylinder["n"])

    flagged, already_flagged = [], []
    for item in results:
        if not item["misprinted"]:
            continue
        entry = by_id[item["id"]]
        key = (item["id"], entry.get("edition") or "manual", int(entry.get("revision") or 1))
        existed = db.execute(
            "SELECT cylinder_id FROM misprint_original WHERE entity=? AND edition=? AND revision=?",
            key,
        ).fetchone()
        if existed is not None:
            already_flagged.append({"entity": key[0], "edition": key[1], "revision": key[2],
                                    "source_cylinder": existed["cylinder_id"]})
            continue
        db.execute(
            "INSERT INTO misprint_original(entity,edition,revision,cylinder_id,tag_number) "
            "VALUES(?,?,?,?,?)",
            (key[0], key[1], key[2], cylinder_id, cylinder["drawn_tag"]),
        )
        flagged.append({"entity": key[0], "edition": key[1], "revision": key[2],
                        "cylinder_id": cylinder_id, "tag_number": cylinder["drawn_tag"]})

    record = {
        "tag_number": cylinder["drawn_tag"],
        "results": results,
        "found_count": found,
        "report_count": report_count,
        "estimator_rule": "report_count = 2 * found_count",
        "flagged_originals": flagged,
        "already_flagged_originals": already_flagged,
    }
    db.execute(
        "UPDATE lottery_cylinder SET status='verified', verification=?, found_count=?, "
        "report_count=?, verified_at=CURRENT_TIMESTAMP WHERE cylinder_id=?",
        (encode(record), found, report_count, cylinder_id),
    )
    return assemble(db, cylinder_id)


def read(db, data):
    cylinder_id = cylinder_id_from(data)
    return assemble(db, cylinder_id)


def list_cylinders(db, data):
    limit = intake.integer(data.get("limit", 20), "limit", 1, 100)
    round_id = data.get("round") or data.get("round_id")
    if round_id is not None:
        round_id = token(round_id, "round")
        rows = db.execute(
            "SELECT cylinder_id,round_id,n,status,drawn_tag,report_count,created_at "
            "FROM lottery_cylinder WHERE round_id=? ORDER BY created_at DESC,cylinder_id DESC LIMIT ?",
            (round_id, limit),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT cylinder_id,round_id,n,status,drawn_tag,report_count,created_at "
            "FROM lottery_cylinder ORDER BY created_at DESC,cylinder_id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"cylinders": [dict(row) for row in rows]}


def list_flags(db, data):
    limit = intake.integer(data.get("limit", 100), "limit", 1, 500)
    rows = db.execute(
        "SELECT entity,edition,revision,cylinder_id,tag_number,created_at "
        "FROM misprint_original ORDER BY created_at DESC,entity DESC,edition DESC LIMIT ?", (limit,)
    ).fetchall()
    return {"originals": [dict(row) for row in rows], "count": len(rows)}


# Descriptive aliases for direct module consumers.
build_cylinder = plan_cylinder
design_cylinder = plan_cylinder
configure_cylinder = configure
draw_tag = draw
submit_verification = verify
read_cylinder = read
