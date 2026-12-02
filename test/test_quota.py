"""Tests for cloudbase-gift-quota-claim/src/quota.py."""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from quota import (  # noqa: E402
    burn_order,
    claim_checklist,
    classify_channel,
    days_until_expiry,
    pack_level,
    reconcile,
    usable_remaining,
    validate_snapshot,
)

TODAY = "2026-12-02"


class TestClassify(unittest.TestCase):
    def test_frontend_sdk_is_gift(self):
        self.assertEqual(classify_channel("miniprogram-frontend-sdk"), "gift")

    def test_timer_is_gift(self):
        self.assertEqual(classify_channel("cloud-function-timer"), "gift")

    def test_server_proxy_is_resource_points(self):
        self.assertEqual(classify_channel("server-proxy-direct"),
                         "resource-points")

    def test_http_cloud_function_is_resource_points(self):
        self.assertEqual(classify_channel("cloud-function-http"),
                         "resource-points")

    def test_unknown_channel(self):
        self.assertEqual(classify_channel("something-else"), "unknown")
        self.assertEqual(classify_channel(None), "unknown")
        self.assertEqual(classify_channel(""), "unknown")


class TestExpiry(unittest.TestCase):
    def test_days_until_expiry(self):
        self.assertEqual(
            days_until_expiry({"pack_expiry": "2026-12-05"}, TODAY), 3)

    def test_expired_is_negative(self):
        self.assertEqual(
            days_until_expiry({"pack_expiry": "2026-11-01"}, TODAY), -31)

    def test_reset_day_this_month(self):
        self.assertEqual(days_until_expiry({"reset_day": 28}, TODAY), 26)

    def test_reset_day_already_passed_rolls_next_month(self):
        # reset on the 1st already passed on Dec 2 -> next reset Jan 1
        self.assertEqual(days_until_expiry({"reset_day": 1}, TODAY), 30)

    def test_reset_day_31_clamps_in_february(self):
        self.assertEqual(
            days_until_expiry({"reset_day": 31}, "2026-02-10"), 18)

    def test_reset_day_31_in_december(self):
        self.assertEqual(
            days_until_expiry({"reset_day": 31}, "2026-12-02"), 29)

    def test_soonest_of_expiry_and_reset_wins(self):
        pack = {"pack_expiry": "2027-01-15", "reset_day": 5}
        self.assertEqual(days_until_expiry(pack, TODAY), 3)

    def test_no_expiry_no_reset_is_none(self):
        self.assertIsNone(days_until_expiry({}, TODAY))

    def test_bad_date_is_none(self):
        self.assertIsNone(days_until_expiry({"pack_expiry": "soon"}, TODAY))

    def test_bad_today_is_none(self):
        self.assertIsNone(
            days_until_expiry({"pack_expiry": "2026-12-05"}, "not-a-date"))


class TestLevel(unittest.TestCase):
    def test_expired(self):
        self.assertEqual(
            pack_level({"pack_expiry": "2026-11-01"}, TODAY), "expired")

    def test_expiring_soon_boundary(self):
        self.assertEqual(
            pack_level({"pack_expiry": "2026-12-09"}, TODAY), "expiring-soon")
        self.assertEqual(
            pack_level({"pack_expiry": "2026-12-10"}, TODAY), "healthy")

    def test_healthy(self):
        self.assertEqual(
            pack_level({"pack_expiry": "2027-03-01"}, TODAY), "healthy")

    def test_no_expiry(self):
        self.assertEqual(pack_level({}, TODAY), "no-expiry")


class TestUsableAndOrder(unittest.TestCase):
    def test_usable_holds_reserve(self):
        self.assertEqual(usable_remaining({"remaining": 5000}, 100), 4900)

    def test_usable_never_negative(self):
        self.assertEqual(usable_remaining({"remaining": 50}, 100), 0)
        self.assertEqual(usable_remaining({"remaining": -5}, 0), 0)
        self.assertEqual(usable_remaining({}, 0), 0)

    def test_burn_order_soonest_first(self):
        packs = [
            {"name": "late", "pack_expiry": "2027-01-15"},
            {"name": "soon", "pack_expiry": "2026-12-05"},
            {"name": "mid", "pack_expiry": "2026-12-20"},
        ]
        self.assertEqual(burn_order(packs, TODAY),
                         ["soon", "mid", "late"])

    def test_burn_order_expired_last(self):
        packs = [
            {"name": "dead", "pack_expiry": "2026-11-01"},
            {"name": "soon", "pack_expiry": "2026-12-05"},
            {"name": "nodate"},
        ]
        self.assertEqual(burn_order(packs, TODAY),
                         ["soon", "nodate", "dead"])

    def test_burn_order_reset_counts(self):
        packs = [
            {"name": "reset28", "reset_day": 28},
            {"name": "expiry05", "pack_expiry": "2026-12-05"},
        ]
        self.assertEqual(burn_order(packs, TODAY),
                         ["expiry05", "reset28"])


class TestReconcile(unittest.TestCase):
    def test_exact_match(self):
        r = reconcile(1200, 5000, 3800)
        self.assertEqual(r, {"observed_used": 1200, "delta": 0,
                             "match": True})

    def test_no_movement_means_wrong_channel(self):
        r = reconcile(1200, 5000, 5000)
        self.assertEqual(r["observed_used"], 0)
        self.assertEqual(r["delta"], -1200)
        self.assertFalse(r["match"])

    def test_overuse(self):
        r = reconcile(100, 5000, 4800)
        self.assertEqual(r["delta"], 100)
        self.assertFalse(r["match"])


class TestValidate(unittest.TestCase):
    def _good(self):
        return {"environments": [
            {"env_id": "example-env-a", "packs": [
                {"name": "example-pack-a", "remaining": 5000,
                 "pack_expiry": "2026-12-05"}]}]}

    def test_good_snapshot(self):
        self.assertEqual(validate_snapshot(self._good()), [])

    def test_not_an_object(self):
        self.assertTrue(validate_snapshot([1, 2]))

    def test_missing_environments(self):
        self.assertTrue(validate_snapshot({}))

    def test_empty_packs(self):
        bad = {"environments": [{"env_id": "e", "packs": []}]}
        self.assertTrue(validate_snapshot(bad))

    def test_negative_remaining(self):
        bad = self._good()
        bad["environments"][0]["packs"][0]["remaining"] = -1
        self.assertTrue(any("remaining" in e for e in validate_snapshot(bad)))

    def test_bad_expiry_date(self):
        bad = self._good()
        bad["environments"][0]["packs"][0]["pack_expiry"] = "tomorrow"
        self.assertTrue(any("pack_expiry" in e for e in validate_snapshot(bad)))

    def test_bad_reset_day(self):
        bad = self._good()
        bad["environments"][0]["packs"][0]["reset_day"] = 32
        self.assertTrue(any("reset_day" in e for e in validate_snapshot(bad)))

    def test_missing_pack_name(self):
        bad = self._good()
        del bad["environments"][0]["packs"][0]["name"]
        self.assertTrue(validate_snapshot(bad))


class TestChecklist(unittest.TestCase):
    def test_empty_env_all_pending(self):
        steps = claim_checklist({"env_id": "e"})
        self.assertTrue(all(not s["done"] for s in steps))
        self.assertEqual(len(steps), 4)

    def test_full_env_all_done(self):
        env = {"env_id": "e",
               "packs": [{"name": "p", "pack_expiry": "2026-12-05"}],
               "channels": ["miniprogram-frontend-sdk"],
               "reconciled": True}
        steps = claim_checklist(env)
        self.assertTrue(all(s["done"] for s in steps))

    def test_server_only_channel_leaves_step_pending(self):
        env = {"env_id": "e",
               "packs": [{"name": "p", "pack_expiry": "2026-12-05"}],
               "channels": ["server-proxy-direct"],
               "reconciled": False}
        steps = {s["step"]: s["done"] for s in claim_checklist(env)}
        self.assertFalse(steps["at least one gift-quota channel configured"])
        self.assertFalse(steps["one test call reconciled against the balance"])


class TestCLI(unittest.TestCase):
    def _run_cli(self, args, payload):
        src = os.path.join(os.path.dirname(__file__), "..", "src", "quota.py")
        proc = subprocess.run(
            [sys.executable, src] + args,
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=30)
        return proc

    def test_cli_classify(self):
        proc = self._run_cli(["classify"], {"channel": "cloud-function-timer"})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["consumes"], "gift")

    def test_cli_level(self):
        proc = self._run_cli(["level", "--today", TODAY],
                             {"name": "p", "pack_expiry": "2026-12-05"})
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["level"], "expiring-soon")
        self.assertEqual(out["days_left"], 3)

    def test_cli_order(self):
        proc = self._run_cli(["order", "--today", TODAY], {"packs": [
            {"name": "b", "pack_expiry": "2027-01-15"},
            {"name": "a", "pack_expiry": "2026-12-05"}]})
        self.assertEqual(json.loads(proc.stdout)["order"], ["a", "b"])

    def test_cli_reconcile(self):
        proc = self._run_cli(["reconcile"],
                             {"expected": 100, "before": 5000, "after": 4900})
        self.assertTrue(json.loads(proc.stdout)["match"])

    def test_cli_validate(self):
        proc = self._run_cli(["validate"], {"environments": [
            {"env_id": "e", "packs": [{"name": "p", "remaining": 5}]}]})
        self.assertEqual(json.loads(proc.stdout)["errors"], [])


if __name__ == "__main__":
    unittest.main()
