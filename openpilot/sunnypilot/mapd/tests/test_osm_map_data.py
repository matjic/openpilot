"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json
import platform
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.mapd.live_map_data.osm_map_data import OsmMapData


class TestOsmMapData(OpenpilotTestCase):
  """The mapd binary reads its position from the memory params as JSON, so mapd_manager has to feed it."""

  LATITUDE = 32.875134
  LONGITUDE = -117.209777
  BEARING = 90.0

  def setup_method(self):
    self.mem_params = Params("/dev/shm/params") if platform.system() != "Darwin" else Params()
    self.mem_params.remove("LastGPSPosition")
    self.map_data = OsmMapData()
    self.pm = messaging.PubMaster(['gpsLocationSP'])

  def location_message(self, has_fix: bool):
    msg = messaging.new_message('gpsLocationSP', valid=has_fix)
    location = msg.gpsLocationSP
    location.hasFix = has_fix
    location.latitude, location.longitude, location.bearingDeg = self.LATITUDE, self.LONGITUDE, self.BEARING
    return msg

  def send_location(self, has_fix: bool) -> None:
    # the first exchange synchronizes the PUB/SUB connection, the second one is actually received
    self.pm.send('gpsLocationSP', self.location_message(has_fix))
    self.map_data.sm.update(1000)
    self.pm.send('gpsLocationSP', self.location_message(has_fix))
    self.map_data.sm.update(1000)

  def read_position(self) -> dict:
    value = self.mem_params.get("LastGPSPosition")
    self.assertIsNotNone(value, "LastGPSPosition was not written for mapd")
    return json.loads(value)

  def test_writes_position_for_mapd(self):
    self.send_location(True)
    self.map_data.tick()

    position = self.read_position()
    self.assertAlmostEqual(position['latitude'], self.LATITUDE, delta=1e-6)
    self.assertAlmostEqual(position['longitude'], self.LONGITUDE, delta=1e-6)
    self.assertAlmostEqual(position['bearing'], self.BEARING, delta=1e-6)

  def test_invalid_localizer_keeps_last_known_position(self):
    self.send_location(True)
    self.map_data.tick()

    self.send_location(False)
    self.map_data.tick()

    position = self.read_position()
    self.assertAlmostEqual(position['latitude'], self.LATITUDE, delta=1e-6)
    self.assertAlmostEqual(position['longitude'], self.LONGITUDE, delta=1e-6)


class TestMapWriterTimestamp(unittest.TestCase):
  def test_independent_updates(self):
    data = OsmMapData.__new__(OsmMapData)
    data.mem_params = MagicMock()
    with tempfile.TemporaryDirectory() as tmp:
      data.mem_params.get_param_path.side_effect = lambda key: Path(tmp) / key
      current, upcoming = Path(tmp) / "MapSpeedLimit", Path(tmp) / "NextMapSpeedLimit"
      self.assertEqual(data.get_speed_limit_timestamp(), 0)
      now = time.time_ns()
      current.touch()
      upcoming.touch()
      os.utime(current, ns=(now, now - 2_000_000_000))
      os.utime(upcoming, ns=(now, now))
      self.assertEqual(data.get_speed_limit_timestamp(), 0)
      os.utime(current, ns=(now, now - 50_000_000))
      self.assertEqual(data.get_speed_limit_timestamp(), (now - 50_000_000) // 1_000_000)
      os.utime(upcoming, ns=(now, now - 100_000_000))
      self.assertEqual(data.get_speed_limit_timestamp(), 0)
      os.utime(upcoming, ns=(now, now + 100_000_000))
      with patch("time.time_ns", return_value=now):
        self.assertEqual(data.get_speed_limit_timestamp(), 0)

  def test_replacement_during_publish(self):
    from openpilot.cereal import log
    data = OsmMapData.__new__(OsmMapData)
    data.sm = MagicMock()
    data.sm.alive = {"gpsLocationSP": True}
    data.sm["gpsLocationSP"].gpsOK = True
    data.localizer_valid = True
    data.pm = MagicMock()
    data.mem_params = MagicMock()
    data.mem_params.get.side_effect = {"MapSpeedLimit": 15., "NextMapSpeedLimit": {}, "RoadName": "Road"}.__getitem__
    data.last_position = None
    event = log.Event.new_message()
    event.init("liveMapDataSP")
    with patch.object(messaging, "new_message", return_value=event), patch.object(data, "get_speed_limit_timestamp", side_effect=[100, 200]):
      data.publish()
    self.assertEqual(event.liveMapDataSP.speedLimitSourceUnixMillis, 0)
