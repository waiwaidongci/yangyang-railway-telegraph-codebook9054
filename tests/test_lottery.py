"""Tests for the twelve-tag lottery cylinder and the restored edition evidence rules."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
import random
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from service.application import Application
from service.domain import lottery, projection, workflow
from service.errors import ServiceError
from service.http_api import ApiServer
from service.scenario import load_steps, play

ROOT = Path(__file__).resolve().parents[1]


def telegram_entry(entry_id, revision=1, code=None, station=None):
    return {
        "id": entry_id, "revision": revision, "scope": "moor-valley",
        "office": "waybill-desk", "code": code or f"RV-{entry_id[-1]}",
        "station": station or f"station-{entry_id}",
        "effective": "1921-01-01", "expires": "1922-01-01",
        "directions": ["dispatch"], "bulletin": f"first print {entry_id}",
    }


def four_edition_entries():
    return [telegram_entry("jia", 1, "RV-1", "station-a"),
            telegram_entry("yi", 1, "RV-2", "station-b"),
            telegram_entry("bing", 1, "RV-3", "station-c"),
            telegram_entry("ding", 1, "RV-4", "station-d")]


def explicit_entries(n):
    return [{"id": f"e{i}", "code": f"CODE-{i}", "edition": "book-first", "revision": 1}
            for i in range(n)]


def random_groups(n, rng):
    count = rng.randint(1, 6)
    groups = []
    for _ in range(count):
        size = rng.randint(1, n)
        groups.append([f"e{i}" for i in sorted(rng.sample(range(n), size))])
    return groups


class CatalogMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = lottery.catalog()

    def test_catalog_is_exhaustive_and_every_design_meets_the_hard_rules(self):
        self.assertEqual(len(self.catalog[4]["designs"]), 28)
        self.assertEqual(len(self.catalog[6]["designs"]), 49755)
        for n, spec in self.catalog.items():
            for design in spec["designs"]:
                vec = design["vec"]
                self.assertEqual(sum(vec), 12, design)
                degrees = [0] * n
                for type_index, count in enumerate(vec):
                    for position in spec["types"][type_index]:
                        degrees[position] += count
                self.assertEqual(degrees, [6] * n, design)
                code = sum(count << (3 * j) for j, count in enumerate(vec))
                self.assertEqual(code, design["code"])

    def test_shipped_loss_figures_match_brute_force(self):
        for n, spec in self.catalog.items():
            indices = range(len(spec["designs"])) if n == 4 else range(0, len(spec["designs"]), 137)
            for index in indices:
                design = spec["designs"][index]
                sequence = []
                for type_index, count in enumerate(design["vec"]):
                    sequence.extend([type_index] * count)
                worst, masks = lottery.brute_worst_loss(n, sequence, spec["types"])
                self.assertEqual(worst, design["loss_num"], (n, index, worst, design["loss_num"]))
                self.assertTrue(masks)

    def test_worked_example_settles_the_balanced_cross_cylinder(self):
        entries = [{"id": name} for name in ("jia", "yi", "bing", "ding")]
        groups = [{"index": 1, "ids": ["jia", "yi"]}, {"index": 2, "ids": ["bing", "ding"]}]
        plan = lottery.plan_cylinder(entries, groups)
        # Every tag must hit both clue groups.
        self.assertTrue(all(g["coverage"] == 12 for g in plan["clue_groups"]))
        # The settled multiset is the balanced cross design: each cross pair
        # (jia,bing),(jia,ding),(yi,bing),(yi,ding) appears exactly three times.
        multiset = sorted(sorted(tag["ids"]) for tag in plan["tags"])
        expected = sorted(sorted(pair) for pair in
                          [("jia", "bing")] * 3 + [("jia", "ding")] * 3
                          + [("yi", "bing")] * 3 + [("yi", "ding")] * 3)
        self.assertEqual(multiset, expected)
        objectives = plan["objectives"]
        self.assertEqual(objectives["auditor"]["best"], 12)
        self.assertEqual(objectives["auditor"]["achieved"], 12)
        self.assertEqual(objectives["editor"]["best_num"], 16)
        self.assertAlmostEqual(objectives["editor"]["best_mean"], 4 / 3)
        self.assertEqual(objectives["selected"]["worst_loss_num"], 24)
        self.assertAlmostEqual(objectives["editor"]["achieved_mean"], 2.0)
        self.assertEqual(objectives["pareto_frontier"], [
            {"min_group_coverage": 12, "worst_loss_num": 24, "worst_mean_penalty": 2.0},
            {"min_group_coverage": 10, "worst_loss_num": 16, "worst_mean_penalty": 4 / 3},
        ])
        self.assertTrue(objectives["pareto_optimal"])
        # The naive group-only AC/BD cylinder scores 4.0 average penalty on
        # the adverse error set {jia,bing}; the settled cylinder scores 2.0.
        naive_tags = [("jia", "bing")] * 6 + [("yi", "ding")] * 6
        adverse = {"jia", "bing"}
        total = 0
        for tag in naive_tags:
            found = sum(1 for item in tag if item in adverse)
            total += (2 * found - 2) ** 2
        self.assertEqual(total / 12, 4.0)
        self.assertLess(objectives["editor"]["achieved_mean"], total / 12)

    def test_report_is_unbiased_for_every_error_set(self):
        entries = explicit_entries(4)
        groups = [{"index": 1, "ids": ["e0", "e1"]}, {"index": 2, "ids": ["e2", "e3"]}]
        plan = lottery.plan_cylinder(entries, groups)
        ids = [e["id"] for e in entries]
        for error_mask in range(1 << 4):
            true_count = error_mask.bit_count()
            reports = []
            for tag in plan["tags"]:
                found = sum(1 for position in tag["positions"] if (error_mask >> position) & 1)
                report = lottery.report_for_found(found, 4)
                self.assertIn(report, (0, 2, 4))
                reports.append(report)
                self.assertEqual(report, lottery.report_for_found(found, 4))
            self.assertAlmostEqual(sum(reports) / 12, true_count)
        # Same found count always yields the same report regardless of identity.
        self.assertEqual(lottery.report_for_found(1, 6), 2)
        self.assertEqual(lottery.report_for_found(3, 6), 6)

    def test_six_singleton_groups_force_six_coverage_and_editor_optimum(self):
        entries = explicit_entries(6)
        groups = [{"index": i + 1, "ids": [f"e{i}"]} for i in range(6)]
        plan = lottery.plan_cylinder(entries, groups)
        self.assertTrue(all(g["coverage"] == 6 for g in plan["clue_groups"]))
        self.assertEqual(plan["objectives"]["auditor"]["best"], 6)
        self.assertEqual(plan["objectives"]["selected"]["worst_loss_num"], 28)
        self.assertAlmostEqual(plan["objectives"]["editor"]["achieved_mean"], 28 / 12)

    def test_random_group_configs_are_lexicographically_optimal_and_pareto_safe(self):
        rng = random.Random(424242)
        catalog = self.catalog
        for _ in range(24):
            n = rng.choice((4, 6))
            entries = explicit_entries(n)
            raw_groups = random_groups(n, rng)
            normalized = [{"index": i + 1, "ids": group} for i, group in enumerate(raw_groups)]
            plan = lottery.plan_cylinder(entries, normalized)
            ids = [e["id"] for e in entries]
            masks = [sum(1 << ids.index(eid) for eid in group) for group in raw_groups]
            # Independent exhaustive scan of the catalog.
            coverage_by_design = []
            best_mu = -1
            for design in catalog[n]["designs"]:
                coverage = [sum(count for tm, count in design["nonzero"] if tm & mask)
                            for mask in masks]
                mu = min(coverage)
                coverage_by_design.append((mu, design["loss_num"]))
                best_mu = max(best_mu, mu)
            min_loss_at_best = min(loss_num for mu, loss_num in coverage_by_design if mu == best_mu)
            self.assertEqual(plan["objectives"]["auditor"]["best"], best_mu)
            self.assertEqual(plan["objectives"]["selected"]["min_group_coverage"], best_mu)
            self.assertEqual(plan["objectives"]["selected"]["worst_loss_num"], min_loss_at_best)
            # No catalog design dominates the settlement in both objectives.
            chosen_loss = min_loss_at_best
            for mu, loss_num in coverage_by_design:
                self.assertFalse(mu >= best_mu and loss_num <= chosen_loss
                                 and (mu > best_mu or loss_num < chosen_loss))


class CylinderActionTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = Application(Path(self.folder.name) / "lottery.db", workflow.configure, workflow.ACTIONS)

    def configure_example(self, **overrides):
        data = {
            "round": "round-example", "cylinder": "cyl-example",
            "entries": [{"id": name} for name in ("jia", "yi", "bing", "ding")],
            "groups": [["jia", "yi"], ["bing", "ding"]],
        }
        data.update(overrides)
        return self.app.dispatch("configure-lottery-cylinder", data)[0]

    def test_full_lifecycle_and_readback(self):
        cyl = self.configure_example()
        self.assertEqual(cyl["status"], "configured")
        self.assertEqual(cyl["tag_count"], 12)
        self.assertEqual([len(tag["ids"]) for tag in cyl["tags"]], [2] * 12)
        self.assertEqual(cyl["entry_appearances"],
                         {"jia": 6, "yi": 6, "bing": 6, "ding": 6})
        self.assertEqual(len(cyl["objectives"]["pareto_frontier"]), 2)

        tag_one = cyl["tags"][0]
        drawn = self.app.dispatch("draw-lottery-tag",
                                  {"cylinder": "cyl-example", "tag_number": tag_one["number"]})[0]
        self.assertEqual(drawn["status"], "opened")
        self.assertEqual(drawn["draw"]["uniform_probability"], "1/12")
        self.assertEqual(drawn["draw"]["tag"]["ids"], tag_one["ids"])
        self.assertEqual({o["id"] for o in drawn["draw"]["tag"]["originals"]}, set(tag_one["ids"]))

        results = [{"id": entry_id, "misprinted": entry_id in {"jia", "bing"}}
                   for entry_id in tag_one["ids"]]
        done = self.app.dispatch("submit-lottery-verification",
                                 {"cylinder": "cyl-example", "verifications": results})[0]
        self.assertEqual(done["status"], "verified")
        self.assertEqual(done["verification"]["found_count"], 2)
        self.assertEqual(done["verification"]["report_count"], 4)
        self.assertEqual({f["entity"] for f in done["verification"]["flagged_originals"]},
                         set(tag_one["ids"]))

        readback = self.app.dispatch("read-lottery-cylinder", {"cylinder": "cyl-example"})[0]
        self.assertEqual(readback["round_id"], "round-example")
        self.assertEqual(readback["objectives"]["selected"]["worst_mean_penalty"], 2.0)
        self.assertEqual(readback["draw"]["tag_number"], tag_one["number"])
        self.assertEqual(readback["verification"]["report_count"], 4)
        self.assertEqual(len(readback["tags"]), 12)

        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("draw-lottery-tag", {"cylinder": "cyl-example", "tag_number": 2})
        self.assertEqual(caught.exception.code, "cylinder_already_opened")

        # Re-submission of an already completed cylinder returns the stored result.
        again = self.app.dispatch("submit-lottery-verification",
                                  {"cylinder": "cyl-example",
                                   "misprinted_ids": tag_one["ids"][:1]})[0]
        self.assertEqual(again["verification"]["report_count"], 4)

    def test_service_draw_is_uniform_range(self):
        numbers = set()
        for index in range(24):
            cyl = self.app.dispatch("configure-lottery-cylinder",
                                    {"entries": explicit_entries(4),
                                     "groups": [["e0", "e1", "e2", "e3"]]})[0]
            drawn = self.app.dispatch("draw-lottery-tag", {"cylinder": cyl["cylinder_id"]})[0]
            self.assertEqual(drawn["draw"]["draw_source"], "service_uniform")
            self.assertTrue(1 <= drawn["draw"]["tag_number"] <= 12)
            numbers.add(drawn["draw"]["tag_number"])
        self.assertLessEqual(len(numbers), 12)

    def test_input_validation(self):
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("configure-lottery-cylinder",
                              {"entries": explicit_entries(5), "groups": [["e0"]]})
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("configure-lottery-cylinder",
                              {"entries": explicit_entries(4), "groups": []})
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("configure-lottery-cylinder",
                              {"entries": explicit_entries(4),
                               "groups": [["e0"], ["e1"], ["e2"], ["e3"], ["e0"], ["e1"], ["e2"]]})
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("configure-lottery-cylinder",
                              {"entries": explicit_entries(4), "groups": [["e9"]]})
        self.assertEqual(caught.exception.status, 422)

        cyl = self.configure_example()
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("submit-lottery-verification",
                              {"cylinder": "cyl-example", "misprinted_ids": ["jia"]})
        self.assertEqual(caught.exception.code, "cylinder_not_opened")
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("draw-lottery-tag",
                               {"cylinder": "cyl-example", "tag_number": 13})
        self.assertEqual(caught.exception.status, 422)
        self.app.dispatch("draw-lottery-tag", {"cylinder": "cyl-example", "tag_number": 1})
        bad = [{"id": "jia", "misprinted": "yes"}, {"id": "bing", "misprinted": False}]
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("submit-lottery-verification",
                              {"cylinder": "cyl-example", "verifications": bad})
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("submit-lottery-verification",
                              {"cylinder": "cyl-example",
                               "verifications": [{"id": "jia", "misprinted": True}]})
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("read-lottery-cylinder", {"cylinder": "missing"})
        self.assertEqual(caught.exception.code, "cylinder_missing")

    def test_duplicate_cylinder_id_is_idempotent_and_round_conflicts(self):
        first = self.configure_example()
        second = self.configure_example()
        self.assertEqual(first["cylinder_id"], second["cylinder_id"])
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch("configure-lottery-cylinder", {
                "round": "round-example", "cylinder": "cyl-other",
                "entries": explicit_entries(4), "groups": [["e0"]]})
        self.assertEqual(caught.exception.code, "round_conflict")

    def test_six_entry_round_with_overlapping_groups(self):
        cyl = self.app.dispatch("configure-lottery-cylinder", {
            "cylinder": "cyl-six", "entries": explicit_entries(6),
            "groups": [["e0", "e1"], ["e1", "e2", "e3"], ["e4", "e5"], ["e0", "e5"]]})[0]
        self.assertEqual(cyl["n"], 6)
        self.assertEqual([len(t["ids"]) for t in cyl["tags"]], [3] * 12)
        self.assertEqual(cyl["entry_appearances"], {f"e{i}": 6 for i in range(6)})
        for group in cyl["clue_groups"]:
            self.assertEqual(len(group["hit_tag_numbers"]), group["coverage"])
            self.assertGreaterEqual(group["coverage"], 1)

    def test_narrative_chinese_ids_and_request_aliases(self):
        cyl = self.app.dispatch("configure-codebook-cylinder", {
            "session": "局-甲乙丙丁", "tube": "筒-示例",
            "entries": [{"id": "甲"}, {"id": "乙"}, {"id": "丙"}, {"id": "丁"}],
            "clues": [["甲", "乙"], ["丙", "丁"]]})[0]
        self.assertEqual(cyl["round_id"], "局-甲乙丙丁")
        self.assertEqual(cyl["cylinder_id"], "筒-示例")
        # Tag 1 is the canonical {甲,丙} cross pair from the brief (position order).
        self.assertEqual(cyl["tags"][0]["ids"], ["甲", "丙"])
        self.assertEqual(cyl["auditor_best"], 12)
        self.assertAlmostEqual(cyl["editor_penalty"], 2.0)
        drawn = self.app.dispatch("draw-codebook-tag",
                                  {"tube_id": "筒-示例", "tag": 1})[0]
        self.assertEqual(drawn["draw"]["tag"]["ids"], ["甲", "丙"])
        done = self.app.dispatch("verify-lottery-tag", {
            "tube": "筒-示例",
            "checks": [{"id": "甲", "correct": False}, {"id": "丙", "correct": False}]})[0]
        self.assertEqual(done["verification"]["report_count"], 4)
        self.assertEqual({f["entity"] for f in done["verification"]["flagged_originals"]},
                         {"甲", "丙"})
        readback = self.app.dispatch("cylinder-detail", {"cylinder_id": "筒-示例"})[0]
        self.assertEqual(readback["verification"]["report_count"], 4)


class RestorationAndEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = Application(Path(self.folder.name) / "archive.db", workflow.configure, workflow.ACTIONS)

    def publish(self, action, data):
        return self.app.dispatch(action, data)[0]

    def build_restored_first_edition(self):
        self.publish("stage-telegraph-circular",
                     {"edition": "first-edition", "source": "archive first print",
                      "entries": four_edition_entries()})
        gen1 = self.publish("publish-telegraph-index",
                            {"edition": "first-edition", "expected_generation": 0})["generation"]
        # The archive reprints one report code verbatim under a new batch/revision.
        reprint = [dict(four_edition_entries()[0], revision=2)]
        self.publish("stage-telegraph-circular",
                     {"edition": "reprint-batch", "source": "archive verbatim reprint", "entries": reprint})
        gen2 = self.publish("publish-telegraph-index",
                            {"edition": "reprint-batch", "expected_generation": gen1})["generation"]
        restored = self.publish("restore-publication",
                                {"expected_generation": gen2, "generation": gen1,
                                 "reason": "recover the four-code first edition"})
        return gen1, gen2, restored["generation"]

    def test_verbatim_reprint_no_longer_shrinks_restored_edition(self):
        gen1, gen2, gen3 = self.build_restored_first_edition()
        with self.app.storage.connection() as db:
            coverage = projection.coverage_by_edition(db, {"generation": gen3, "scope": "moor-valley"})
            by_edition = {row["edition"]: row["active_records"] for row in coverage["coverage"]}
            self.assertEqual(by_edition["first-edition"], 4)
            self.assertNotIn("reprint-batch", by_edition)
            restored_rows = projection.view(db, gen3)
            self.assertEqual(len(restored_rows), 4)
            jia = next(row for row in restored_rows if row["id"] == "jia")
            self.assertEqual(jia["edition"], "first-edition")
            self.assertEqual(jia["source_revision"], 1)
            # The high-water revision fence still remembers revision 2.
            late = [dict(four_edition_entries()[0], revision=1)]
            self.publish("stage-telegraph-circular",
                         {"edition": "late-old-batch", "source": "late old record", "entries": late})
            result = self.publish("publish-telegraph-index",
                                  {"edition": "late-old-batch", "expected_generation": gen3})
            self.assertEqual(result["applied"], 0)
            self.assertEqual(result["ignored"], 1)
            omission = projection.omissions(db, {"generation": gen3 + 1})["omissions"][0]
            self.assertEqual(omission["reason"], "revision_fence")
            self.assertEqual(omission["current_revision"], 2)
            self.assertEqual(projection.view(db, gen3 + 1), restored_rows)

    def test_flagged_original_leaves_daily_lookup_but_stored_slip_keeps_evidence(self):
        gen1, gen2, gen3 = self.build_restored_first_edition()
        # A lookup slip captured against the restored edition references the
        # first-edition original that the audit is about to condemn.
        slip_query = {"scope": "moor-valley", "office": "waybill-desk",
                      "day": "1921-06-01", "code": "RV-1"}
        slip = self.publish("record-telegram-lookup", {"trace": "slip-day", "query": slip_query})
        self.assertEqual(slip["outcome"], "origin_located")

        cyl = self.publish("configure-lottery-cylinder", {
            "round": "round-evidence", "cylinder": "cyl-evidence",
            "generation": gen3, "scope": "moor-valley",
            "groups": [["jia", "bing"], ["yi", "ding"]]})
        tag = next(tag for tag in cyl["tags"] if "jia" in tag["ids"])
        self.publish("draw-lottery-tag", {"cylinder": "cyl-evidence", "tag_number": tag["number"]})
        results = [{"id": entry_id, "misprinted": entry_id == "jia"} for entry_id in tag["ids"]]
        done = self.publish("submit-lottery-verification",
                            {"cylinder": "cyl-evidence", "verifications": results})
        self.assertEqual(done["verification"]["report_count"], 2 * done["verification"]["found_count"])
        self.assertTrue(any(f["entity"] == "jia" and f["edition"] == "first-edition"
                            and f["revision"] == 1 for f in done["verification"]["flagged_originals"]))

        # Daily lookup no longer cites the condemned original.
        fresh = self.publish("resolve-telegraph-origin", slip_query)
        self.assertNotIn("jia", [match["id"] for match in fresh["matches"]])
        with self.app.storage.connection() as db:
            current = projection.view(db, gen3)
            self.assertEqual({row["id"] for row in current}, {"yi", "bing", "ding"})

        # The already-stored lookup slip still shows the misprinted original
        # exactly as referenced on that day.
        details = self.publish("read-reading-trace", {"trace": "slip-day"})
        stored_jia = next(match for match in details["original"]["matches"] if match["id"] == "jia")
        self.assertEqual(stored_jia["edition"], "first-edition")
        self.assertEqual(stored_jia["source_revision"], 1)
        self.assertEqual(stored_jia["code"], "rv1")

        # Restoring the old edition again must not bring the flagged original back.
        restored_again = self.publish("restore-publication",
                                      {"expected_generation": gen3, "generation": gen1,
                                       "reason": "restore old edition again"})
        again = self.publish("resolve-telegraph-origin", slip_query)
        self.assertNotIn("jia", [match["id"] for match in again["matches"]])
        with self.app.storage.connection() as db:
            rows = projection.view(db, restored_again["generation"])
            self.assertNotIn("jia", {row["id"] for row in rows})

    def test_concurrent_verification_and_identical_text_new_revision_remain_queryable(self):
        gen1, gen2, gen3 = self.build_restored_first_edition()
        cyl = self.publish("configure-lottery-cylinder", {
            "round": "round-concurrent", "cylinder": "cyl-concurrent",
            "generation": gen3, "scope": "moor-valley",
            "groups": [["jia", "yi", "bing", "ding"]]})
        tag = next(tag for tag in cyl["tags"] if "jia" in tag["ids"])
        self.publish("draw-lottery-tag", {"cylinder": "cyl-concurrent", "tag_number": tag["number"]})
        results = [{"id": entry_id, "misprinted": entry_id == "jia"} for entry_id in tag["ids"]]
        # Pre-stage the new revision: identical payload text, new batch and revision.
        identical_new_rev = [dict(four_edition_entries()[0], revision=5)]
        self.publish("stage-telegraph-circular",
                     {"edition": "new-revision-batch", "source": "later identical reissue",
                      "entries": identical_new_rev})

        def verify():
            return self.app.dispatch("submit-lottery-verification",
                                     {"cylinder": "cyl-concurrent", "verifications": results})[0]

        def publish_new():
            return self.app.dispatch("publish-telegraph-index",
                                      {"edition": "new-revision-batch",
                                       "expected_generation": gen3})[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            verify_future = pool.submit(verify)
            publish_future = pool.submit(publish_new)
            verified = verify_future.result(timeout=10)
            published = publish_future.result(timeout=10)
        self.assertEqual(published["applied"], 1)
        self.assertEqual(verified["verification"]["report_count"],
                         2 * verified["verification"]["found_count"])

        query = {"scope": "moor-valley", "office": "waybill-desk",
                 "day": "1921-06-01", "code": "RV-1"}
        result = self.publish("resolve-telegraph-origin", query)
        jia_matches = [m for m in result["matches"] if m["id"] == "jia"]
        self.assertEqual(len(jia_matches), 1)
        self.assertEqual(jia_matches[0]["edition"], "new-revision-batch")
        self.assertEqual(jia_matches[0]["source_revision"], 5)
        # The condemned exact original remains quarantined.
        flags = self.publish("list-misprint-originals", {})
        keys = {(f["entity"], f["edition"], f["revision"]) for f in flags["originals"]}
        self.assertIn(("jia", "first-edition", 1), keys)
        self.assertNotIn(("jia", "new-revision-batch", 5), keys)


class LatencyTests(unittest.TestCase):
    def test_configure_p95_is_below_500_milliseconds(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = Application(Path(folder.name) / "latency.db", workflow.configure, workflow.ACTIONS)
        rng = random.Random(99)
        samples = []
        # Warm the catalog cache exactly as a long-lived service process would.
        app.dispatch("configure-lottery-cylinder",
                     {"entries": explicit_entries(6), "groups": [["e0", "e1", "e2", "e3", "e4", "e5"]]})
        for i in range(60):
            n = 4 if i % 2 == 0 else 6
            data = {"entries": explicit_entries(n), "groups": random_groups(n, rng)}
            started = time.perf_counter()
            app.dispatch("configure-lottery-cylinder", data)
            samples.append((time.perf_counter() - started) * 1000)
        samples.sort()
        p95 = samples[math.ceil(0.95 * len(samples)) - 1]
        self.assertLess(p95, 500, f"p95 configure latency was {p95:.1f} ms")


class LotteryScenarioFixtureTests(unittest.TestCase):
    def test_lottery_demo_scenario_plays_end_to_end(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = Application(Path(folder.name) / "scenario.db", workflow.configure, workflow.ACTIONS)
        steps = load_steps(ROOT / "fixtures" / "lottery-demo.json")
        result = play(app, steps)
        self.assertEqual(result["passed"], len(steps))
        cylinder = app.dispatch("read-lottery-cylinder",
                                {"cylinder": "lottery-demo-cyl"})[0]
        self.assertEqual(cylinder["verification"]["report_count"], 4)
        self.assertEqual({f["entity"] for f in cylinder["verification"]["flagged_originals"]},
                         {"jia", "bing"})


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = Application(Path(self.folder.name) / "transport.db",
                              workflow.configure, workflow.ACTIONS)
        self.api = ApiServer(("127.0.0.1", 0), self.app)
        self.addCleanup(self.api.server_close)
        self.worker = threading.Thread(target=self.api.serve_forever,
                                       kwargs={"poll_interval": 0.02}, daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.api.shutdown)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection(*self.api.server_address, timeout=5)
        self.addCleanup(conn.close)
        payload = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, payload, headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())

    def test_http_flow_and_action_discovery(self):
        status, listing = self.request("GET", "/v1/actions")
        self.assertEqual(status, 200)
        self.assertIn("configure-lottery-cylinder", listing["actions"])
        self.assertIn("draw-lottery-tag", listing["actions"])
        self.assertIn("submit-lottery-verification", listing["actions"])
        self.assertIn("read-lottery-cylinder", listing["actions"])

        body = {"cylinder": "http-cyl", "entries": [{"id": n} for n in ("jia", "yi", "bing", "ding")],
                "groups": [["jia", "yi"], ["bing", "ding"]]}
        status, payload = self.request("POST", "/v1/actions/configure-lottery-cylinder", body)
        self.assertEqual(status, 200, payload)
        cyl = payload["result"]
        self.assertEqual(cyl["objectives"]["selected"]["worst_mean_penalty"], 2.0)
        tag_number = cyl["tags"][0]["number"]

        status, payload = self.request("POST", "/v1/actions/draw-lottery-tag",
                                       {"cylinder": "http-cyl", "tag_number": tag_number})
        self.assertEqual(status, 200, payload)
        tag_ids = payload["result"]["draw"]["tag"]["ids"]

        status, payload = self.request("POST", "/v1/actions/submit-lottery-verification",
                                       {"cylinder": "http-cyl",
                                        "verifications": [{"id": i, "misprinted": False} for i in tag_ids]})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["result"]["verification"]["report_count"], 0)

        status, payload = self.request("POST", "/v1/actions/read-lottery-cylinder",
                                       {"cylinder": "http-cyl"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"]["status"], "verified")

    def test_cli_subcommand_runs_the_lottery_action(self):
        db_path = Path(self.folder.name) / "cli.db"
        command = [sys.executable, "-m", "service", "--db", str(db_path),
                   "configure-lottery-cylinder", "--json",
                   json.dumps({"entries": explicit_entries(4), "groups": [["e0", "e1"], ["e2", "e3"]]})]
        completed = subprocess.run(command, cwd=ROOT, check=False, capture_output=True,
                                   text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        parsed = json.loads(completed.stdout)
        self.assertEqual(parsed["result"]["n"], 4)
        self.assertEqual(len(parsed["result"]["tags"]), 12)


if __name__ == "__main__":
    unittest.main()
