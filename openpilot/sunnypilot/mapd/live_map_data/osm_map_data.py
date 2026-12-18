"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json
import os
import platform
import time

from openpilot.common.params import Params
from openpilot.sunnypilot.mapd.live_map_data.base_map_data import BaseMapData
from openpilot.sunnypilot.navd.helpers import Coordinate


class OsmMapData(BaseMapData):
  def __init__(self):
    super().__init__()
    self.mem_params = Params("/dev/shm/params") if platform.system() != "Darwin" else self.params

  def update_location(self) -> None:
    location = self.sm['gpsLocationSP']
    self.localizer_valid = self.sm.valid['gpsLocationSP'] and location.hasFix

    if self.localizer_valid:
      self.last_bearing = location.bearingDeg
      self.last_position = Coordinate(location.latitude, location.longitude)

    if self.last_position is None:
      return

    params = {
      "latitude": self.last_position.latitude,
      "longitude": self.last_position.longitude,
    }

    if self.last_bearing is not None:
      params['bearing'] = self.last_bearing

    # mapd reads its position from the memory params as JSON, so write it for the mapd binary.
    # LastGPSPosition is registered as BYTES (ubloxd owns the persistent copy for pigeond),
    # so the JSON payload has to be encoded here.
    self.mem_params.put("LastGPSPosition", json.dumps(params).encode(), block=True)

  def get_speed_limit_timestamp(self) -> int:
    # mapd v1.12 writes these independently. Losing the road match can leave only
    # the current limit unchanged even while the next-limit file is refreshed.
    try:
      current = os.stat(self.mem_params.get_param_path("MapSpeedLimit")).st_mtime_ns
      upcoming = os.stat(self.mem_params.get_param_path("NextMapSpeedLimit")).st_mtime_ns
    except OSError:
      return 0
    # The writer emits current then upcoming in a one-second loop. Reject
    # reversed, future and widely separated writes instead of mixing cycles.
    if not 0 < current <= upcoming <= time.time_ns() or upcoming - current > 250_000_000:
      return 0
    return current // 1_000_000

  def get_current_speed_limit(self) -> float:
    return float(self.mem_params.get("MapSpeedLimit") or 0.0)

  def get_current_road_name(self) -> str:
    return str(self.mem_params.get("RoadName") or "")

  def get_next_speed_limit_and_distance(self) -> tuple[float, float]:
    next_speed_limit_section_str = self.mem_params.get("NextMapSpeedLimit")
    next_speed_limit_section = next_speed_limit_section_str if next_speed_limit_section_str else {}
    next_speed_limit = next_speed_limit_section.get('speedlimit', 0.0)
    next_speed_limit_latitude = next_speed_limit_section.get('latitude')
    next_speed_limit_longitude = next_speed_limit_section.get('longitude')
    if self.last_position is None or next_speed_limit_latitude is None or next_speed_limit_longitude is None:
      return 0., 0.
    if -90 <= next_speed_limit_latitude <= 90 and -180 <= next_speed_limit_longitude <= 180:
      next_speed_limit_coordinates = Coordinate(next_speed_limit_latitude, next_speed_limit_longitude)
      return next_speed_limit, self.last_position.distance_to(next_speed_limit_coordinates)
    return 0., 0.
