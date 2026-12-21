import json
import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.subaru.subarucan import subaru_checksum
from opendbc.car.subaru.values import CAR, DBC
from openpilot.sunnypilot.selfdrive.car.outback_signals import FIELDS, FRESH_NS, Signals


def frame(src, address, raw):
  data = bytearray(raw.to_bytes(8, "little"))
  data[0] = subaru_checksum(address, None, data)
  return SimpleNamespace(src=src, address=address, dat=bytes(data))


class TestOutbackSignals(unittest.TestCase):
  def test_candidates(self):
    obs = Signals()
    obs.update(10, [frame(1, 0x32B, (3 << 24) | (1 << 35) | (1 << 45)), frame(1, 0x139, 6 << 61)])
    obs.update(11, [frame(src, 0x32B, 0) for src in (0, 2, 129, 193)])
    row = obs.snapshot(11)
    self.assertEqual(row["epb_state_candidate"], 3)
    self.assertEqual(row["epb_applied_candidate"], 1)
    self.assertEqual(row["avh_enabled_candidate"], 1)
    self.assertEqual(row["avh_active_candidate"], 0)
    self.assertEqual(row["brake_hold_code"], 6)
    self.assertIsNone(row["acc_hold"])
    self.assertEqual(json.loads(json.dumps(row)), row)
    obs.update(12, [frame(1, 0x32B, 1 << 46)])
    self.assertEqual(obs.snapshot(12)["avh_active_candidate"], 1)

  def test_dbc(self):
    packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])
    obs = Signals()
    for name, bus, values, expected in (
      ("Cruise_Status", 1, {"Cruise_Set_Speed": 302, "Cruise_Activated": 1}, {"status_target": 302, "status_engaged": 1}),
      ("Cruise_Buttons", 1, {"Set": 1, "Main": 1}, {"main_button": 1, "set_button": 1, "resume_button": 0}),
      ("ES_DashStatus", 2, {"Cruise_Set_Speed": 40, "Cruise_State": 3}, {"dash_target": 40, "dash_state": 3}),
      ("ES_LKAS_State", 2, {"LKAS_Dash_State": 2, "LKAS_Alert": 13}, {"lane_state": 2, "lane_alert": 13}),
      ("ES_Infotainment", 2, {"LKAS_State_Infotainment": 5}, {"infotainment_state": 5}),
      ("ES_Distance", 1, {"Cruise_EPB": 1}, {"cruise_epb": 1}),
      ("ES_Status", 1, {"Cruise_Hold": 1}, {"acc_hold": 1}),
      ("Dashlights", 0, {"UNITS": 1}, {"units_mph": 1}),
    ):
      addr, data, src = packer.make_can_msg(name, bus, values)
      obs.update(10, [SimpleNamespace(src=src, address=addr, dat=data)])
      self.assertEqual({k: obs.snapshot(10)[k] for k in expected}, expected)

  def test_freshness_and_invalid_samples(self):
    obs = Signals()
    good = frame(1, 0x32B, 0)
    obs.update(10, [good])
    self.assertEqual(obs.snapshot(10 + FRESH_NS)["epb_state_candidate"], 0)
    for t in (9, 11 + FRESH_NS):
      self.assertIsNone(obs.snapshot(t)["epb_state_candidate"])
    for data in (b"", bytes(8)):
      obs.update(10, [good, SimpleNamespace(src=1, address=0x32B, dat=data)])
      self.assertIsNone(obs.snapshot(10)["epb_state_candidate"])
    obs.update(11, [frame(bus, addr, 0) for bus, addr in FIELDS])
    obs.update(10, [good])
    self.assertTrue(all(v is None for v in obs.snapshot(11).values()))
