"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import random
import time

from openpilot.common.parameterized import parameterized

from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import LIMIT_MAX_MAP_DATA_AGE

from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver, ALL_SOURCES
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy
from openpilot.common.test import OpenpilotTestCase

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source


def create_mock(properties, mocker):
  mock = mocker.MagicMock()
  for _property, value in properties.items():
    setattr(mock, _property, value)
  return mock


def setup_sm_mock(mocker):
  cruise_speed_limit = random.uniform(0, 120)
  live_map_data_limit = random.uniform(0, 120)

  car_state = create_mock({
    'gasPressed': False,
    'brakePressed': False,
    'standstill': False,
  }, mocker)
  car_state_sp = create_mock({
    'speedLimit': cruise_speed_limit,
  }, mocker)
  live_map_data = create_mock({
    'speedLimitSourceUnixMillis': int(time.time() * 1e3),  # noqa: TID251
    'speedLimit': live_map_data_limit,
    'speedLimitValid': True,
    'speedLimitAhead': 0.,
    'speedLimitAheadValid': 0.,
    'speedLimitAheadDistance': 0.,
  }, mocker)
  gps_data = create_mock({
    'hasFix': True,
    'unixTimestampMillis': time.time() * 1e3,  # noqa: TID251
  }, mocker)
  sm_mock = mocker.MagicMock()
  sm_mock.logMonoTime = {"liveMapDataSP": time.monotonic_ns()}
  sm_mock.valid = {"liveMapDataSP": True, "gpsLocation": True, "gpsLocationExternal": True}
  sm_mock.__getitem__.side_effect = lambda key: {
    'carState': car_state,
    'liveMapDataSP': live_map_data,
    'carStateSP': car_state_sp,
    'gpsLocation': gps_data,
    'gpsLocationExternal': gps_data,
  }[key]
  return sm_mock


parametrized_policies = parameterized.expand(
  [
    (Policy.car_state_only, 'carStateSP', SpeedLimitSource.car),
    (Policy.car_state_priority, 'carStateSP', SpeedLimitSource.car),
    (Policy.map_data_only, 'liveMapDataSP', SpeedLimitSource.map),
    (Policy.map_data_priority, 'liveMapDataSP', SpeedLimitSource.map),
  ],
  names=["policy", "sm_key", "function_key"]
)


def resolver_class():
  return SpeedLimitResolver


class TestSpeedLimitResolverValidation(OpenpilotTestCase):

  @parameterized.expand(list(Policy), names=["policy"])
  def test_initial_state(self, resolver_class, policy):
    resolver = resolver_class()
    resolver.policy = policy
    for source in ALL_SOURCES:
      if source in resolver.limit_solutions:
        assert resolver.limit_solutions[source] == 0.
        assert resolver.distance_solutions[source] == 0.

  @parametrized_policies
  def test_resolver(self, resolver_class, policy, sm_key, function_key, mocker):
    resolver = resolver_class()
    resolver.policy = policy
    sm_mock = setup_sm_mock(mocker)
    source_speed_limit = sm_mock[sm_key].speedLimit

    # Assert the resolver
    resolver.update(source_speed_limit, sm_mock)
    assert resolver.speed_limit == source_speed_limit
    assert resolver.source == ALL_SOURCES[function_key]

  def test_resolver_combined(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.combined
    sm_mock = setup_sm_mock(mocker)
    socket_to_source = {'carStateSP': SpeedLimitSource.car, 'liveMapDataSP': SpeedLimitSource.map}
    minimum_key, minimum_speed_limit = min(
      ((key, sm_mock[key].speedLimit) for key in
       socket_to_source.keys()), key=lambda x: x[1])

    # Assert the resolver
    resolver.update(minimum_speed_limit, sm_mock)
    assert resolver.speed_limit == minimum_speed_limit
    assert resolver.source == socket_to_source[minimum_key]

  @parametrized_policies
  def test_parser(self, resolver_class, policy, sm_key, function_key, mocker):
    resolver = resolver_class()
    resolver.policy = policy
    sm_mock = setup_sm_mock(mocker)
    source_speed_limit = sm_mock[sm_key].speedLimit

    # Assert the parsing
    resolver.update(source_speed_limit, sm_mock)
    assert resolver.limit_solutions[ALL_SOURCES[function_key]] == source_speed_limit
    assert resolver.distance_solutions[ALL_SOURCES[function_key]] == 0.

  @parameterized.expand(list(Policy), names=["policy"])
  def test_resolve_interaction_in_update(self, resolver_class, policy, mocker):
    v_ego = 50
    resolver = resolver_class()
    resolver.policy = policy

    sm_mock = setup_sm_mock(mocker)
    resolver.update(v_ego, sm_mock)

    # After resolution
    assert resolver.speed_limit is not None
    assert resolver.distance is not None
    assert resolver.source is not None

  @parameterized.expand(list(Policy), names=["policy"])
  def test_old_map_data_ignored(self, resolver_class, policy, mocker):
    resolver = resolver_class()
    resolver.policy = policy
    sm_mock = setup_sm_mock(mocker)
    sm_mock['gpsLocation'].unixTimestampMillis = (time.time() - 2 * LIMIT_MAX_MAP_DATA_AGE) * 1e3  # noqa: TID251
    resolver._get_from_map_data(sm_mock)
    assert resolver.limit_solutions[SpeedLimitSource.map] == 0.
    assert resolver.distance_solutions[SpeedLimitSource.map] == 0.

  def test_map_publication_age(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1  # Keep the selected policy through the simulated updates.
    sm = setup_sm_mock(mocker)
    sm["carStateSP"].speedLimit = 0.
    now = time.monotonic()
    clock = mocker.patch("time.monotonic", return_value=now)
    sm.logMonoTime["liveMapDataSP"] = int((now - 2.) * 1e9)
    data = sm["liveMapDataSP"]
    data.speedLimit = 20.
    data.speedLimitAheadValid = True
    data.speedLimitAhead = 10.
    data.speedLimitAheadDistance = 180.
    resolver.update(20., sm)
    assert resolver.speed_limit == 10.
    assert abs(resolver.distance - 140.) < 0.001
    clock.return_value += LIMIT_MAX_MAP_DATA_AGE
    resolver.update(20., sm)
    assert not resolver.speed_limit_valid
    assert not resolver.speed_limit_last_valid

  @parameterized.expand([0., 10., 15.], names=["current"])
  def test_no_early_increase_when_above_both_limits(self, resolver_class, mocker, current):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1  # Keep the selected policy through the simulated updates.
    sm = setup_sm_mock(mocker)
    data = sm["liveMapDataSP"]
    data.speedLimitValid = current > 0.
    data.speedLimit = current
    data.speedLimitAheadValid = True
    data.speedLimitAhead = 15.
    data.speedLimitAheadDistance = 80.
    resolver.update(20., sm)
    assert resolver.speed_limit == current
    assert resolver.distance == 0.

  def test_excluded_map_expiry_preserves_last_car_limit(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.car_state_only
    resolver.frame = 1  # Keep the selected policy through the simulated updates.
    sm = setup_sm_mock(mocker)
    sm["carStateSP"].speedLimit = 20.
    sm["liveMapDataSP"].speedLimit = 15.
    clock = mocker.patch("time.monotonic", return_value=time.monotonic())
    resolver.update(20., sm)
    assert resolver.source == SpeedLimitSource.car
    last_final = resolver.speed_limit_final_last

    sm["carStateSP"].speedLimit = 0.
    resolver.update(20., sm)
    assert resolver.limit_solutions[SpeedLimitSource.map] == 15.
    assert not resolver.speed_limit_valid

    clock.return_value += 2 * LIMIT_MAX_MAP_DATA_AGE
    resolver.update(20., sm)
    assert resolver.speed_limit_last == 20.
    assert resolver.speed_limit_final_last == last_final

  def test_slowing_for_lower_limit_does_not_restore_higher_target(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1  # Keep the selected policy through the simulated updates.
    sm = setup_sm_mock(mocker)
    sm["carStateSP"].speedLimit = 0.
    data = sm["liveMapDataSP"]
    data.speedLimit, data.speedLimitAhead, data.speedLimitAheadValid = 30., 15., True
    for speed, distance in ((25., 80.), (18., 65.), (15., 45.)):
      data.speedLimitAheadDistance = distance
      resolver.update(speed, sm)
      assert resolver.speed_limit == 15.
    data.speedLimit, data.speedLimitAhead = 15., 30.
    resolver.update(15., sm)
    assert resolver.speed_limit == 15.

  def test_same_limits_on_distant_sign_do_not_keep_approach(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1
    sm = setup_sm_mock(mocker)
    sm["carStateSP"].speedLimit = 0.
    data = sm["liveMapDataSP"]
    data.speedLimit, data.speedLimitAhead, data.speedLimitAheadValid = 30., 15., True
    for speed, distance, expected in ((25., 80., 15.), (18., 65., 15.), (18., 67., 15.), (18., 2000., 30.), (25., 80., 15.)):
      data.speedLimitAheadDistance = distance
      resolver.update(speed, sm)
      assert resolver.speed_limit == expected

  def test_malformed_sign_does_not_restore_high_limit(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1
    sm = setup_sm_mock(mocker)
    sm["carStateSP"].speedLimit = 0.
    data = sm["liveMapDataSP"]
    data.speedLimit, data.speedLimitAhead, data.speedLimitAheadValid = 30., 15., True
    data.speedLimitAheadDistance = 80.
    resolver.update(25., sm)
    deadline = resolver._map_limit_expiry
    for distance in (-1., float("nan"), float("inf")):
      data.speedLimitAheadDistance = distance
      resolver.update(18., sm)
      assert not resolver.speed_limit_valid
      assert resolver.speed_limit_last == 15.
      assert resolver._map_limit_expiry == deadline

  def test_republished_map_keeps_writer_deadline(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_only
    resolver.frame = 1  # Keep the selected policy through the simulated updates.
    sm = setup_sm_mock(mocker)
    sm["liveMapDataSP"].speedLimit = 15.
    sm["carStateSP"].speedLimit = 0.
    wall = mocker.patch("time.time", return_value=time.time())  # noqa: TID251
    mono = mocker.patch("time.monotonic", return_value=time.monotonic())
    sm["liveMapDataSP"].speedLimitSourceUnixMillis = int((wall.return_value - LIMIT_MAX_MAP_DATA_AGE + 1) * 1000)
    resolver.update(20., sm)
    assert resolver.speed_limit == 15.
    wall.return_value += 2.
    mono.return_value += 2.
    sm.logMonoTime["liveMapDataSP"] = int(mono.return_value * 1e9)
    resolver.update(20., sm)
    assert not resolver.speed_limit_valid
    assert not resolver.speed_limit_last_valid

  def test_missing_writer_timestamp_or_fix(self, resolver_class, mocker):
    resolver = resolver_class()
    sm = setup_sm_mock(mocker)
    sm['gpsLocation'].hasFix = False
    assert resolver._get_from_map_data(sm) is None
    sm['gpsLocation'].hasFix = True
    sm["liveMapDataSP"].speedLimitSourceUnixMillis = 0
    assert resolver._get_from_map_data(sm) is None

  def test_invalid_map(self, resolver_class, mocker):
    resolver = resolver_class()
    sm = setup_sm_mock(mocker)
    sm.valid["liveMapDataSP"] = False
    resolver._get_from_map_data(sm)
    assert resolver.limit_solutions[SpeedLimitSource.map] == 0.

  def test_maneuver_messages_without_metadata(self, resolver_class, mocker):
    resolver = resolver_class()
    resolver.policy = Policy.map_data_priority
    sm = setup_sm_mock(mocker)
    messages = {key: sm[key] for key in ('carStateSP', 'gpsLocation', 'liveMapDataSP')}
    messages['carStateSP'].speedLimit = 20.
    resolver.update(20., messages)
    assert resolver.source == SpeedLimitSource.car
    assert resolver.limit_solutions[SpeedLimitSource.map] == 0.
