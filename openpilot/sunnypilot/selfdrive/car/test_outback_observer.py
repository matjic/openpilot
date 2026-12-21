import unittest
from types import SimpleNamespace
from unittest.mock import patch

from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.outback_observer import MS, SERVICES, Observer, encode, main
from openpilot.sunnypilot.selfdrive.car.test_outback_signals import frame
from tools.car_porting.subaru_observer import extract


class Inputs(dict):
  def __init__(self):
    super().__init__((k, getattr(messaging.new_message(k), k)) for k in SERVICES)
    self.logMonoTime = dict.fromkeys(SERVICES, 0)
    self.valid = dict.fromkeys(SERVICES, True)


class TestObserver(unittest.TestCase):
  def setUp(self):
    self.obs = Observer()
    self.sm = Inputs()
    cs = self.sm["carState"]
    cs.canValid = True
    cs.vEgo = 15
    cs.cruiseState.available = cs.cruiseState.enabled = True
    cs.cruiseState.speedCluster = 45 * CV.MPH_TO_MS
    self.sm["carControl"].enabled = True
    r = self.sm["longitudinalPlanSP"].speedLimit.resolver
    r.source = "map"
    r.speedLimitValid = True
    r.speedLimit = r.speedLimitFinal = 40 * CV.MPH_TO_MS

  def step(self, ms, target=45):
    now = ms * MS
    self.sm.logMonoTime = dict.fromkeys(SERVICES, now)
    frames = [frame(0, 0x390, 1 << 24), frame(1, 0x241, (target << 56) | (1 << 55)),
              frame(2, 0x321, 45 << 40), frame(1, 0x146, 0), frame(1, 0x222, 0)]
    return self.obs.step(now, self.sm, [SimpleNamespace(valid=True, logMonoTime=now, can=frames)])

  def test_round_trip_and_feedback(self):
    rows = [r for t in range(0, 1601, 100) if (r := self.step(t))]
    self.assertEqual([r["time_ns"] // MS for r in rows], [0, 500, 1500])
    self.assertEqual(rows[-1]["shadow"]["decision"], "decrease")
    self.assertEqual(list(extract([encode(r).as_reader() for r in rows], {})), rows)
    row = self.step(1700, 40)
    self.assertEqual(row["shadow"]["decision"], "suppress")
    self.assertIn("feedback", row["shadow"]["reasons"])

  def test_short_cancel(self):
    self.step(0)
    self.sm["carControl"].cruiseControl.cancel = True
    self.assertIsNone(self.step(10))
    self.sm["carControl"].cruiseControl.cancel = False
    self.assertEqual(self.step(100)["onsets_ns"]["cancel"], 10 * MS)
    self.assertIsNone(self.step(200))
    row = self.obs.step(1000 * MS, self.sm, [])
    self.assertIsNone(row["signals"]["units_mph"])
    self.assertIn("invalid", row["shadow"]["reasons"])

  def test_only_log_topic(self):
    with patch.object(messaging, "SubMaster") as sub, patch.object(messaging, "PubMaster") as pub, \
         patch.object(messaging, "sub_sock"), patch.object(messaging, "drain_sock", return_value=[]):
      sub.return_value = self.sm
      self.sm.update = unittest.mock.Mock(side_effect=[None, StopIteration])
      with self.assertRaises(StopIteration):
        main()
      pub.assert_called_once_with(["customReservedRawData0"])
      topic, msg = pub.return_value.send.call_args.args
      self.assertEqual(topic, "customReservedRawData0")
      self.assertEqual(msg.which(), topic)
