import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from outback_icbm_replay.validation import compare, predict, summarize, windows


class TestValidation(unittest.TestCase):
  def test_manual_predictions(self):
    window = {"before": {"ES_DashStatus": 35}, "button": "Set", "duration_ms": 100}
    self.assertEqual(predict(window), {"ES_DashStatus": [(100, 30)], "Cruise_Status": [(130, 30)]})
    window["duration_ms"] = 1550
    self.assertEqual(predict(window), {"ES_DashStatus": [(820, 34), (1570, 33)], "Cruise_Status": [(760, 34), (1510, 33)]})

  def test_missing_segment(self):
    with TemporaryDirectory() as root:
      for index in (0, 2):
        folder = Path(root) / f"00000000--14a0789a18--{index}"
        folder.mkdir()
        (folder / "rlog.zst").touch()
      with self.assertRaisesRegex(ValueError, "numbered segments"):
        list(windows(Path(root)))

  def test_invalid_baseline(self):
    window = {"manual_suppressed": True, "category": "active", "speed": 10, "stopped": False, "valid": True,
              "conventional": False, "gas": False, "brake": False, "before": {"ES_DashStatus": 30, "Cruise_Status": 30}}
    for change, reason in (({"valid": False}, "invalid_can"), ({"speed": float("nan")}, "invalid_speed"),
                           ({"before": {"ES_DashStatus": 30}}, "invalid_baseline"),
                           ({"before": {"ES_DashStatus": 0, "Cruise_Status": 0}}, "invalid_baseline"),
                           ({"before": {"ES_DashStatus": 30, "Cruise_Status": 35}}, "feedback_disagreement")):
      with self.subTest(change=change):
        result = compare({**window, **change})
        self.assertIn(reason, result["excluded"])
        self.assertNotIn("sequence_match", result)
        self.assertNotIn("experiments", result)

  def test_invalid_ecm_feedback_excludes_dashboard_timing(self):
    window = {"manual_suppressed": True, "category": "active", "speed": 10, "stopped": False, "valid": True,
              "conventional": False, "gas": False, "brake": False, "before": {"ES_DashStatus": 35, "Cruise_Status": 35},
              "button": "Set", "duration_ms": 100, "hold_exit": False, "engagement": False,
              "observed": {"ES_DashStatus": [(90, 30)], "Cruise_Status": [(130, 0)]}}
    row = compare(window)
    self.assertEqual(row["excluded"], ["invalid_feedback"])
    self.assertEqual(summarize([row])["timing"]["ES_DashStatus"], {"changes": 0, "mae_ms": None})

  @unittest.skipUnless(os.getenv("OUTBACK_OBNEW"), "Set OUTBACK_OBNEW to the December 20 capture")
  def test_december20_windows(self):
    rows = [compare(w) for w in windows(Path(os.environ["OUTBACK_OBNEW"]), "dec20")]
    stats = summarize(rows)
    self.assertEqual(stats["categories"], {"active": 19, "inactive": 27, "hold": 2})
    self.assertEqual(stats["observations"], {"manual_suppressed": 48, "hold_exit": 2, "engagement": 9})
    self.assertEqual(stats["sequence_matches"], 19)
    intermediate = stats["strategies"]["intermediate"]
    self.assertEqual(intermediate["generic"]["runs"], 15)
    self.assertEqual(intermediate["generic"]["settled"], 0)
    self.assertGreater(intermediate["generic"]["reversals"], 0)
    self.assertEqual(intermediate["guarded"]["reversals"], 0)

  @unittest.skipUnless(os.getenv("OUTBACK_OBMON"), "Set OUTBACK_OBMON to the December 16 captures")
  def test_december_windows(self):
    rows = [compare(w) for w in windows(Path(os.environ["OUTBACK_OBMON"]))]
    stats = summarize(rows)
    self.assertEqual(stats["categories"], {"active": 23, "inactive": 10, "hold": 6})
    self.assertEqual(stats["observations"], {"manual_suppressed": 39, "hold_exit": 6, "engagement": 7})
    self.assertEqual(stats["sequence_matches"], 23)
    self.assertEqual(stats["timing"]["Cruise_Status"], {"changes": 24, "mae_ms": 14.71})
    self.assertEqual(stats["timing"]["ES_DashStatus"], {"changes": 24, "mae_ms": 18.38})
    for scenario, count, reachable in (("retrospective", 20, 18), ("intermediate", 15, 0)):
      scores = stats["strategies"][scenario]
      self.assertEqual(scores["generic"]["settled"], reachable)
      self.assertGreater(scores["generic"]["reversals"], 0)
      self.assertEqual(scores["guarded"]["settled"], reachable)
      self.assertEqual(scores["guarded"]["reversals"], 0)
      self.assertEqual(scores["selective"], {"runs": count, "settled": count, "absolute_error_sum": 0,
                                             "overshoots": 0, "reversals": 0})
