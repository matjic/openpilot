import importlib.util
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from opendbc.car import structs
from opendbc.car.subaru.values import CAR, SubaruFlags, SubaruSafetyFlags
from openpilot.cereal import log
from openpilot.selfdrive.car import card as card_module


def can_event(log_ns: int) -> bytes:
  msg = log.Event.new_message(valid=True, logMonoTime=log_ns)
  msg.init('can', 1)
  return msg.to_bytes()


class FakeParams:
  def __init__(self):
    self.bools = {
      "IsReleaseSpBranch": False,
      "OpenpilotEnabledToggle": True,
    }

  def get_bool(self, key, *args, **kwargs):
    return self.bools.get(key, False)

  def get(self, *args, **kwargs):
    return None

  def put(self, *args, **kwargs):
    pass

  def put_bool(self, *args, **kwargs):
    pass


class FakeSubMaster:
  def __init__(self, *args, **kwargs):
    self.frame = 0
    self.car_control = SimpleNamespace(enabled=False)

  def update(self, *args, **kwargs):
    pass

  def __getitem__(self, service):
    if service == 'carControl':
      return self.car_control
    return None

  def all_alive(self, services):
    return True


class FakeVCruiseHelper:
  def __init__(self, *args, **kwargs):
    self.v_cruise_kph = 0.
    self.v_cruise_cluster_kph = 0.

  def update_speed_limit_assist(self, *args, **kwargs):
    pass

  def update_v_cruise(self, *args, **kwargs):
    pass

  def initialize_v_cruise(self, *args, **kwargs):
    pass


def make_car(outback_flags=None):
  cs = structs.CarState(canValid=True, vEgo=15.)
  cs_sp = structs.CarStateSP()
  cp = SimpleNamespace(
    carFingerprint="HYUNDAI_SONATA",
    dashcamOnly=False,
    secOcRequired=False,
    to_bytes=lambda: b"CP",
  )
  if outback_flags is not None:
    cp.carFingerprint = CAR.SUBARU_OUTBACK
    cp.flags = SubaruFlags.HAS_CRUISE_BUTTONS
    cp.safetyConfigs = [SimpleNamespace(safetyParam=int(outback_flags))]
  sm = FakeSubMaster()
  ci = SimpleNamespace(
    CP=cp,
    CP_SP=object(),
    CC=SimpleNamespace(),
    CS=SimpleNamespace(),
    update=lambda can_list: (cs, cs_sp),
  )
  ri = SimpleNamespace(update=lambda can_list: None)

  with mock.patch.object(card_module, "Params", FakeParams), \
       mock.patch.object(card_module, "can_comm_callbacks", return_value=(None, None)), \
       mock.patch.object(card_module, "set_alternative_experience"), \
       mock.patch.object(card_module, "set_car_specific_params"), \
       mock.patch.object(card_module, "convert_to_capnp", return_value=SimpleNamespace(to_bytes=lambda: b"SP")), \
       mock.patch.object(card_module, "VCruiseHelper", FakeVCruiseHelper), \
       mock.patch.object(card_module, "Ratekeeper", return_value=SimpleNamespace(remaining=0., monitor_time=lambda: None)), \
       mock.patch.object(card_module.messaging, "sub_sock", return_value=object()), \
       mock.patch.object(card_module.messaging, "SubMaster", return_value=sm), \
       mock.patch.object(card_module.messaging, "PubMaster", return_value=SimpleNamespace(sock={"sendcan": object()})):
    car = card_module.Car(CI=ci, RI=ri)
  return car, cs, ci


class TestCardReplay(unittest.TestCase):
  def test_outback_consumer_requires_swipe_flag(self):
    flags = SubaruSafetyFlags.GEN2 | SubaruSafetyFlags.OUTBACK_LKAS
    self.assertIsNone(make_car(flags)[0].outback_swipe)
    self.assertIsNotNone(make_car(flags | SubaruSafetyFlags.OUTBACK_SWIPE)[0].outback_swipe)

  def test_module_import_without_replay_env_uses_later_environment(self):
    spec = importlib.util.spec_from_file_location("card_replay_import_check", card_module.__file__)
    assert spec is not None and spec.loader is not None
    fresh_card = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, {}, clear=False):
      os.environ.pop("REPLAY", None)
      spec.loader.exec_module(fresh_card)
      self.assertFalse(fresh_card._is_replay())
      os.environ["REPLAY"] = "1"
      self.assertTrue(fresh_card._is_replay())

  def test_replay_timing_uses_environment_after_import(self):
    with mock.patch.object(card_module, "REPLAY", None), \
         mock.patch.dict(os.environ, {}, clear=False):
      os.environ.pop("REPLAY", None)
      self.assertFalse(card_module._is_replay())
      os.environ["REPLAY"] = "1"
      self.assertTrue(card_module._is_replay())

      car, cs, ci = make_car()
      recorded_ns = 12_345_678_900
      car.can_log_mono_time = recorded_ns
      car.initialized_prev = True
      car.sm = SimpleNamespace(all_alive=lambda services: True)
      applied = []

      def apply(CC, CC_SP, now_nanos):
        applied.append(now_nanos)
        return None, []

      car.CI = SimpleNamespace(CC=None, apply=apply)
      car.pm = SimpleNamespace(send=lambda *args: None)

      with mock.patch.object(card_module, "can_list_to_can_capnp", return_value=b""), \
           mock.patch.object(card_module.time, "monotonic", side_effect=AssertionError("host monotonic clock used")):
        car.controls_update(cs, ci.CC, None)

      self.assertEqual(applied, [recorded_ns])

  def test_empty_first_can_read_is_safe_and_populated_can_uses_recorded_time(self):
    with mock.patch.object(card_module, "REPLAY", None), \
         mock.patch.dict(os.environ, {"REPLAY": "1"}, clear=False):
      car, cs, _ = make_car()
      self.assertEqual(car.can_log_mono_time, 0)

      with mock.patch.object(card_module.messaging, "drain_sock_raw", return_value=[]):
        returned_cs, _, _ = car.state_update()
      self.assertIs(returned_cs, cs)
      self.assertEqual(car.can_rcv_cum_timeout_counter, 1)
      self.assertEqual(car.can_log_mono_time, 0)

      recorded_ns = 7_000_000_000
      with mock.patch.object(card_module.messaging, "drain_sock_raw", return_value=[can_event(recorded_ns)]):
        car.state_update()
      self.assertEqual(car.can_log_mono_time, recorded_ns)
      self.assertEqual(car.can_rcv_cum_timeout_counter, 1)


if __name__ == "__main__":
  unittest.main()
