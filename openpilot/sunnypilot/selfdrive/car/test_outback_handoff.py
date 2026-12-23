import unittest
from types import SimpleNamespace
from unittest import mock

from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.cereal.services import SERVICE_LIST
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.outback_swipe import (REQUEST_MAX_AGE_NS, REQUEST_SERVICE, SwipeDecision,
                                                             SwipeRequest, SwipeRequestConsumer,
                                                             make_swipe_request, parse_swipe_request)


MS = 1_000_000


def gesture(direction, emitted_ns):
  return make_swipe_request(direction, emitted_ns, emitted_ns - 70 * MS)


def vehicle_state():
  cs = structs.CarState(canValid=True, canTimeNs=1, outbackDriverInputsTsNanos=1,
                        esDistanceTsNanos=1, cruiseControlTsNanos=1, esDashStatusTsNanos=1, vEgo=15.)
  cs.cruiseState.enabled = True
  cs.cruiseState.available = True
  cs.cruiseState.speedCluster = 35 * CV.MPH_TO_MS
  return cs


class CardSubMaster:
  def __init__(self, *, alive=True, valid=True, updated=True, initialized=True):
    self.updated = {'carControl': updated, REQUEST_SERVICE: False}
    self.valid = {'carControl': valid, REQUEST_SERVICE: True}
    self.seen = {'onroadEvents': True}
    self.alive = alive
    self.initialized = initialized
    self.cc = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False), enabled=False)
    self.request = None

  def set_car_control(self, *, updated=True, alive=True, valid=True):
    self.updated['carControl'] = updated
    self.alive = alive
    self.valid['carControl'] = valid

  def set_request(self, msg):
    self.updated[REQUEST_SERVICE] = msg is not None
    self.request = msg.outbackCruiseRequest if msg is not None else None
    self.valid[REQUEST_SERVICE] = msg.valid if msg is not None else True

  def __getitem__(self, service):
    if service == 'onroadEvents':
      from openpilot.selfdrive.car.card import EventName
      return [] if self.initialized else [SimpleNamespace(name=EventName.selfdriveInitializing)]
    if service == 'carControl':
      return self.cc
    if service in ('carControlSP', 'longitudinalPlanSP'):
      return None
    if service == REQUEST_SERVICE:
      return self.request
    raise KeyError(service)

  def all_alive(self, services):
    return self.alive if services == ['carControl'] else True

  def update(self, timeout=100):
    pass


class CardController:
  def __init__(self):
    self.requests = []
    self.directions = []
    self.discards = 0

  def request_outback_swipe(self, direction, now_ns, *, request_id):
    self.request_id = request_id
    self.directions.append(direction)
    self.requests.append((direction, now_ns))
    return True

  def discard_unapplied_outback_swipe(self):
    self.discards += 1


class TestOutbackHandoff(unittest.TestCase):
  def setUp(self):
    self.cs = vehicle_state()
    self.cc = structs.CarControl()
    self.consumer = SwipeRequestConsumer()
    self.now = 1_000_000_000

  def update(self, request=None, *, car_control_ready=True, initialized=True):
    return self.consumer.update(self.now, self.cs.as_reader(), self.cc.as_reader(), request,
                               car_control_ready=car_control_ready, initialized=initialized)

  def send(self, direction=1, age_ms=10, valid=True, dt_ms=100):
    self.now += dt_ms * MS
    emitted_ns = self.now - age_ms * MS
    return self.update(SwipeRequest(direction, emitted_ns, emitted_ns, valid, emitted_ns - 70 * MS))

  def test_one_intent_per_swipe_and_successive_swipes(self):
    self.assertIsNone(gesture(0, self.now))
    self.assertIsNone(gesture(2, self.now))
    self.update()
    last_id = None
    for direction in (1, -1, 1):
      request = gesture(direction, self.now + 80 * MS)
      last_id = request.request_id
      self.now += 100 * MS
      decision = self.update(request)
      self.assertEqual((decision.direction, decision.reasons), (direction, ()))
    self.now += 100 * MS
    duplicate = self.update(gesture(1, last_id))
    self.assertEqual((duplicate.direction, duplicate.reasons), (None, ("duplicate",)))

  def test_invalid_ids_do_not_advance_watermark(self):
    self.update()
    self.now += 100 * MS
    maximum = 2**64 - 1
    self.assertEqual(self.update(gesture(1, maximum)).reasons, ("future",))
    self.assertEqual(self.update(SwipeRequest(1, maximum, self.now)).reasons, ("invalid_id",))
    request = gesture(1, self.now)
    self.assertEqual(self.update(request).direction, 1)
    self.assertEqual(self.update(request).reasons, ("duplicate",))

  def test_stale_future_and_invalid_requests(self):
    self.update()
    self.now += 700 * MS
    row = self.update(gesture(1, self.now - (REQUEST_MAX_AGE_NS // MS + 1) * MS))
    self.assertEqual((row.direction, row.reasons), (None, ("stale", "before_engagement")))
    self.now += 100 * MS
    future = self.update(gesture(1, self.now + 1))
    self.assertIn("future", future.reasons)
    for field, value, reason in (
      ("direction", 0, "invalid_direction"),
      ("valid", False, "invalid_message"),
      ("request_id", 0, "invalid_id"),
    ):
      req = gesture(1, self.now)
      args = {"direction": req.direction, "request_id": req.request_id, "emitted_ns": req.emitted_ns, "valid": req.valid}
      args[field] = value
      row = self.consumer.update(self.now, self.cs.as_reader(), self.cc.as_reader(), SwipeRequest(**args))
      self.assertIn(reason, row.reasons)

  def test_before_start_and_restart(self):
    old = gesture(1, self.now - 10 * MS)
    row = self.update(old)
    self.assertIn("before_start", row.reasons)
    self.assertIsNone(row.direction)

    # A fresh consumer after restart rejects a replayed request from before it started.
    restarted = SwipeRequestConsumer()
    later = self.now + 500 * MS
    row = restarted.update(later, self.cs.as_reader(), self.cc.as_reader(), gesture(1, self.now))
    self.assertIn("before_start", row.reasons)
    self.assertIsNone(row.direction)

  def test_time_regression_resets_session(self):
    self.update()
    self.assertEqual(self.send().direction, 1)
    self.now -= 500 * MS
    row = self.update(gesture(1, self.now - MS))
    self.assertIsNone(row.direction)
    self.assertIn("before_start", row.reasons)
    fresh = self.send()
    self.assertEqual(fresh.direction, 1)

  def test_disengagement_reengagement_and_hold(self):
    self.update()
    first = self.send()
    self.assertEqual(first.direction, 1)

    self.cs.cruiseState.enabled = False
    self.now += 100 * MS
    disengaged = self.update(gesture(1, self.now - 10 * MS))
    self.assertIn("cruise_inactive", disengaged.reasons)
    self.assertIsNone(disengaged.direction)

    self.cs.cruiseState.enabled = True
    self.now += 100 * MS
    self.update()
    old_request = self.update(gesture(1, self.now - 50 * MS))
    self.assertIn("before_engagement", old_request.reasons)
    self.assertIsNone(old_request.direction)

    fresh = self.send(age_ms=20)
    self.assertEqual(fresh.direction, 1)

    self.cs.cruiseState.standstill = True
    hold = self.send()
    self.assertIn("hold", hold.reasons)
    self.assertIsNone(hold.direction)

  def test_wheel_button_brake_gas_and_cancel(self):
    self.update()
    button = car.CarState.ButtonEvent.new_message(type="resumeCruise", pressed=True)
    cases = (
      ("wheel_button", lambda: setattr(self.cs, "buttonEvents", [button])),
      ("brake", lambda: setattr(self.cs, "brakePressed", True)),
      ("gas", lambda: setattr(self.cs, "gasPressed", True)),
      ("cancel", lambda: setattr(self.cc.cruiseControl, "cancel", True)),
    )
    for reason, setter in cases:
      setter()
      row = self.send(age_ms=10)
      self.assertIn(reason, row.reasons)
      self.assertIsNone(row.direction)
      if reason == "wheel_button":
        self.cs.buttonEvents = []
      elif reason in ("brake", "gas"):
        setattr(self.cs, reason + "Pressed", False)
      else:
        self.cc.cruiseControl.cancel = False
      self.now += 100 * MS
      self.assertEqual(self.update().reasons, ())

  def test_invalid_can_and_vehicle_state_guard(self):
    self.update()
    cases = (
      ("invalid_can", lambda: setattr(self.cs, "canValid", False)),
      ("hold", lambda: setattr(self.cs, "standstill", True)),
      ("parking_brake", lambda: setattr(self.cs, "parkingBrake", True)),
      ("not_moving", lambda: setattr(self.cs, "vEgo", 0.)),
      ("fault", lambda: setattr(self.cs, "accFaulted", True)),
      ("non_adaptive", lambda: setattr(self.cs.cruiseState, "nonAdaptive", True)),
      ("invalid_target", lambda: setattr(self.cs.cruiseState, "speedCluster", 0.)),
    )
    for reason, setter in cases:
      setter()
      row = self.send()
      self.assertIn(reason, row.reasons)
      self.assertIsNone(row.direction)
      self.now += 100 * MS
      # Restore all fields before the next case.
      self.cs.canValid = True
      self.cs.standstill = False
      self.cs.parkingBrake = False
      self.cs.vEgo = 15.
      self.cs.accFaulted = False
      self.cs.cruiseState.nonAdaptive = False
      self.cs.cruiseState.speedCluster = 35 * CV.MPH_TO_MS
      self.update()

  def test_held_wheel_button_blocks_until_release(self):
    self.update()
    self.cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type="resumeCruise", pressed=True)]
    self.now += 100 * MS
    self.update()
    self.cs.buttonEvents = []
    self.now += 100 * MS
    held = self.send()
    self.assertIn("wheel_button", held.reasons)
    self.assertIsNone(held.direction)
    self.cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type="resumeCruise", pressed=False)]
    self.now += 100 * MS
    self.update()
    self.cs.buttonEvents = []
    self.assertIn("before_engagement", self.send(age_ms=0).reasons)
    released = self.send(age_ms=0)
    self.assertEqual(released.direction, 1)

  def test_overlapping_wheel_buttons_keep_driver_priority(self):
    for release_order in (("resumeCruise", "setCruise"), ("setCruise", "resumeCruise")):
      with self.subTest(release_order=release_order):
        consumer = SwipeRequestConsumer()
        now = self.now
        consumer.update(now, self.cs.as_reader(), self.cc.as_reader())
        for button in ("resumeCruise", "setCruise"):
          now += 100 * MS
          self.cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type=button, pressed=True)]
          consumer.update(now, self.cs.as_reader(), self.cc.as_reader())
        for request_id, button in enumerate(release_order, start=1):
          now += 100 * MS
          self.cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type=button, pressed=False)]
          consumer.update(now, self.cs.as_reader(), self.cc.as_reader())
          self.cs.buttonEvents = []
          now += 100 * MS
          consumer.update(now, self.cs.as_reader(), self.cc.as_reader())
          now += 100 * MS
          request = gesture(1, now)
          decision = consumer.update(now, self.cs.as_reader(), self.cc.as_reader(), request)
          if request_id == 1:
            self.assertIn("wheel_button", decision.reasons)
            self.assertIsNone(decision.direction)
          else:
            self.assertEqual(decision.direction, 1)
        self.cs.buttonEvents = []

  def test_lkas_events_do_not_block_or_persist(self):
    self.update()
    lkas_press = car.CarState.ButtonEvent.new_message(type="lkas", pressed=True)
    lkas_release = car.CarState.ButtonEvent.new_message(type="lkas", pressed=False)

    self.cs.buttonEvents = [lkas_press]
    accepted = self.send(age_ms=10)
    self.assertEqual((accepted.direction, accepted.reasons), (1, ()))
    self.assertEqual(self.consumer.wheel_buttons_down, set())

    self.cs.buttonEvents = [lkas_press]
    self.now += 100 * MS
    self.assertEqual(self.update().reasons, ())

    self.cs.buttonEvents = [lkas_release]
    accepted_release = self.send(age_ms=10)
    self.assertEqual((accepted_release.direction, accepted_release.reasons), (1, ()))
    self.assertEqual(self.consumer.wheel_buttons_down, set())

  def test_physical_buttons_block_and_persist(self):
    for button in ("mainCruise", "setCruise", "resumeCruise"):
      with self.subTest(button=button):
        cs = vehicle_state()
        cc = structs.CarControl()
        consumer = SwipeRequestConsumer()
        now = self.now
        self.assertEqual(consumer.update(now, cs.as_reader(), cc.as_reader()).reasons, ())

        # A complete physical tap in one batch blocks that update without persisting.
        cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type=button, pressed=True),
                           car.CarState.ButtonEvent.new_message(type=button, pressed=False)]
        now += 100 * MS
        row = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, now - 10 * MS))
        self.assertIsNone(row.direction)
        self.assertIn("wheel_button", row.reasons)
        self.assertEqual(consumer.wheel_buttons_down, set())

        cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type=button, pressed=True)]
        now += 100 * MS
        consumer.update(now, cs.as_reader(), cc.as_reader())
        self.assertEqual(consumer.wheel_buttons_down, {button})

        cs.buttonEvents = []
        now += 100 * MS
        held = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, now - 10 * MS))
        self.assertIsNone(held.direction)
        self.assertIn("wheel_button", held.reasons)

        cs.buttonEvents = [car.CarState.ButtonEvent.new_message(type=button, pressed=False)]
        now += 100 * MS
        released = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, now - 10 * MS))
        self.assertIsNone(released.direction)
        self.assertIn("wheel_button", released.reasons)
        self.assertEqual(consumer.wheel_buttons_down, set())
        cs.buttonEvents = []

        now += 100 * MS
        consumer.update(now, cs.as_reader(), cc.as_reader())
        now += 100 * MS
        fresh = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, now))
        self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_transient_gas_and_factory_cancel_fields(self):
    self.update()
    cases = (
      ("outbackSwipeInterrupted", ("interrupted",)),
      ("gasPressedAny", ("gas",)),
      ("outbackFactoryCancel", ("cancel", "factory_cancel")),
    )
    for field, expected_reasons in cases:
      with self.subTest(field=field):
        self.now += 100 * MS
        setattr(self.cs, field, True)
        blocked = self.send(age_ms=10)
        emitted_ns = self.now
        self.assertIsNone(blocked.direction)
        for reason in expected_reasons:
          self.assertIn(reason, blocked.reasons)
        setattr(self.cs, field, False)
        self.now += 100 * MS
        delayed = self.update(gesture(1, emitted_ns))
        self.assertIsNone(delayed.direction)
        self.assertIn("before_engagement", delayed.reasons)
        self.now += 100 * MS
        fresh = self.update(gesture(1, self.now))
        self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_delayed_requests_rejected_after_eligibility_interruptions(self):
    self.update()
    wheel_tap = [car.CarState.ButtonEvent.new_message(type="resumeCruise", pressed=True),
                 car.CarState.ButtonEvent.new_message(type="resumeCruise", pressed=False)]
    cases = (
      (lambda: setattr(self.cs, "gasPressed", True), lambda: setattr(self.cs, "gasPressed", False)),
      (lambda: setattr(self.cs, "buttonEvents", wheel_tap), lambda: setattr(self.cs, "buttonEvents", [])),
      (lambda: setattr(self.cc.cruiseControl, "cancel", True), lambda: setattr(self.cc.cruiseControl, "cancel", False)),
    )
    for i, (interrupt, recover) in enumerate(cases):
      with self.subTest(interruption=i):
        self.now += 100 * MS
        emitted_ns = self.now
        interrupt()
        self.update()
        recover()
        self.now += 100 * MS
        delayed = self.update(gesture(1, emitted_ns))
        self.assertEqual(delayed.direction, None)
        self.assertIn("before_engagement", delayed.reasons)
        fresh = self.send(age_ms=0)
        self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_delayed_requests_rejected_across_dead_and_invalid_car_control(self):
    def update(consumer, now, cs, cc, ready, request=None):
      return consumer.update(now, cs.as_reader(), cc.as_reader(), request, car_control_ready=ready)

    for outage in ("dead", "invalid"):
      for emitted_phase in ("before", "during"):
        for delivered_phase in ("during", "after"):
          with self.subTest(outage=outage, emitted_phase=emitted_phase, delivered_phase=delivered_phase):
            cs = vehicle_state()
            cc = structs.CarControl()
            consumer = SwipeRequestConsumer()
            now = self.now
            alive, valid = True, True

            self.assertEqual(update(consumer, now, cs, cc, alive and valid).reasons, ())
            now += 100 * MS
            self.assertEqual(update(consumer, now, cs, cc, alive and valid).reasons, ())
            now += 100 * MS
            emitted_ns = now - 100 * MS

            # card computes all_alive(carControl) and valid separately.
            if outage == "dead":
              alive = False
            else:
              valid = False
            # No-request outage tick must break eligibility.
            self.assertEqual(update(consumer, now, cs, cc, alive and valid).reasons, ())
            if emitted_phase == "during":
              emitted_ns = now
            now += 100 * MS

            if delivered_phase == "during":
              during = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, emitted_ns),
                                       car_control_ready=alive and valid)
              self.assertIsNone(during.direction)
              self.assertIn("control_not_ready", during.reasons)
              self.assertIn("before_engagement", during.reasons)
            else:
              alive, valid = True, True
              self.assertEqual(update(consumer, now, cs, cc, alive and valid).reasons, ())
              now += 100 * MS
              delayed = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, emitted_ns),
                                        car_control_ready=alive and valid)
              self.assertIsNone(delayed.direction)
              self.assertIn("before_engagement", delayed.reasons)
              self.assertNotIn("control_not_ready", delayed.reasons)
            alive, valid = True, True
            now += 100 * MS
            self.assertEqual(update(consumer, now, cs, cc, alive and valid).reasons, ())
            now += 100 * MS
            fresh = consumer.update(now, cs.as_reader(), cc.as_reader(), gesture(1, now - MS),
                                    car_control_ready=alive and valid)
            self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_initialization_gate_rejects_delayed_and_recovers(self):
    consumer = SwipeRequestConsumer()
    now = self.now

    def update(request=None, initialized=True):
      return consumer.update(now, self.cs.as_reader(), self.cc.as_reader(), request, initialized=initialized)

    self.assertEqual(update(initialized=False).reasons, ())
    now += 100 * MS
    emitted_ns = now - MS
    during = update(gesture(1, emitted_ns), initialized=False)
    self.assertIsNone(during.direction)
    self.assertIn("not_initialized", during.reasons)

    now += 100 * MS
    self.assertEqual(update(initialized=True).reasons, ())
    delayed = update(gesture(1, emitted_ns + 1))
    self.assertIsNone(delayed.direction)
    self.assertIn("before_engagement", delayed.reasons)
    self.assertNotIn("not_initialized", delayed.reasons)

    now += 100 * MS
    fresh = update(gesture(1, now - MS), initialized=True)
    self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_readiness_false_breaks_eligibility_on_restart(self):
    consumer = SwipeRequestConsumer()
    now = self.now
    self.assertEqual(consumer.update(now, self.cs.as_reader(), self.cc.as_reader()).reasons, ())

    # Time regression restarts the session; readiness false keeps it ineligible.
    now -= 500 * MS
    self.assertEqual(consumer.update(now, self.cs.as_reader(), self.cc.as_reader(),
                                    car_control_ready=False).reasons, ())
    emitted_ns = now + 50 * MS
    now += 100 * MS
    self.assertEqual(consumer.update(now, self.cs.as_reader(), self.cc.as_reader()).reasons, ())
    delayed = consumer.update(now, self.cs.as_reader(), self.cc.as_reader(), gesture(1, emitted_ns))
    self.assertIsNone(delayed.direction)
    self.assertIn("before_engagement", delayed.reasons)

    now += 100 * MS
    fresh = consumer.update(now, self.cs.as_reader(), self.cc.as_reader(), gesture(1, now - MS))
    self.assertEqual((fresh.direction, fresh.reasons), (1, ()))

  def test_replay_equivalent_control_readiness_and_initialization(self):
    def run(replay):
      cs = vehicle_state()
      cc = structs.CarControl()
      consumer = SwipeRequestConsumer()
      now = self.now

      def update(request=None, car_control_ready=True, initialized=True):
        if replay:
          serialized = cs.to_bytes()
          cs.clear_write_flag()
          with car.CarState.from_bytes(serialized) as replay_state:
            return consumer.update(now, replay_state, cc.as_reader(), request,
                                   car_control_ready=car_control_ready, initialized=initialized)
        return consumer.update(now, cs.as_reader(), cc.as_reader(), request,
                               car_control_ready=car_control_ready, initialized=initialized)

      update()
      now += 100 * MS
      emitted_ns = now
      update(car_control_ready=False)
      now += 100 * MS
      delayed = update(gesture(1, emitted_ns))
      now += 100 * MS
      update()
      now += 100 * MS
      during = update(gesture(1, now - MS), car_control_ready=False)
      now += 100 * MS
      update(initialized=False)
      now += 100 * MS
      update()
      now += 100 * MS
      fresh = update(gesture(1, now - MS))
      return delayed, during, fresh

    live = run(False)
    replayed = run(True)
    self.assertEqual(replayed, live)
    self.assertIsNone(live[0].direction)
    self.assertIn("before_engagement", live[0].reasons)
    self.assertIsNone(live[1].direction)
    self.assertIn("control_not_ready", live[1].reasons)
    self.assertEqual((live[2].direction, live[2].reasons), (1, ()))

  def test_replay_equivalent_delayed_intervention_and_factory_units(self):
    def run(replay):
      cs = vehicle_state()
      cs.cruiseState.speedCluster = 30 * CV.KPH_TO_MS
      cs.cruiseState.speedClusterMetric = True
      cc = structs.CarControl()
      consumer = SwipeRequestConsumer()
      now = self.now

      def update(request=None):
        state = cs.as_reader()
        if replay:
          serialized = cs.to_bytes()
          cs.clear_write_flag()
          with car.CarState.from_bytes(serialized) as replay_state:
            return consumer.update(now, replay_state, cc.as_reader(), request)
        return consumer.update(now, state, cc.as_reader(), request)

      update()
      now += 100 * MS
      emitted_ns = now
      cs.gasPressed = True
      update()
      cs.gasPressed = False
      now += 100 * MS
      delayed = update(gesture(1, emitted_ns))
      now += 100 * MS
      fresh = update(gesture(1, now))
      return delayed, fresh

    live = run(False)
    replayed = run(True)
    self.assertEqual(replayed, live)
    self.assertIsNone(live[0].direction)
    self.assertIn("before_engagement", live[0].reasons)
    self.assertEqual((live[1].direction, live[1].reasons), (1, ()))

  def test_reachability_uses_factory_units(self):
    self.update()
    self.cs.cruiseState.speedCluster = 20 * CV.MPH_TO_MS
    down = self.send(direction=-1)
    self.assertEqual((down.direction, down.reasons), (None, ("unreachable_target",)))
    up = self.send()
    self.assertEqual(up.direction, 1)
    self.cs.cruiseState.speedCluster = 30 * CV.KPH_TO_MS
    self.cs.cruiseState.speedClusterMetric = True
    metric_down = self.consumer.update(self.now + 100 * MS, self.cs.as_reader(), self.cc.as_reader(),
                                       gesture(-1, self.now + 90 * MS))
    self.assertEqual((metric_down.direction, metric_down.reasons), (None, ("unreachable_target",)))
    metric_up = self.consumer.update(self.now + 200 * MS, self.cs.as_reader(), self.cc.as_reader(),
                                     gesture(1, self.now + 190 * MS))
    self.assertEqual((metric_up.direction, metric_up.reasons), (1, ()))

  def test_rejected_request_does_not_replay(self):
    self.update()
    self.cs.brakePressed = True
    row = self.send()
    self.assertIn("brake", row.reasons)
    self.cs.brakePressed = False
    self.now += 100 * MS
    replay = self.update(gesture(1, self.now - 110 * MS))
    self.assertEqual((replay.direction, replay.reasons), (None, ("duplicate",)))
    fresh = self.send()
    self.assertEqual(fresh.direction, 1)

  def test_process_replay_request_timestamps(self):
    from openpilot.selfdrive.test.process_replay.process_replay import CONFIGS

    card_config = next(cfg for cfg in CONFIGS if cfg.proc_name == "card")
    self.assertIn(REQUEST_SERVICE, card_config.pubs)
    route_start = 1_000_000_000_000
    consumer = SwipeRequestConsumer()
    consumer.update(route_start, self.cs.as_reader(), self.cc.as_reader())

    def replay_request(emitted_ns, can_ns):
      msg = log.Event.new_message()
      msg.valid = True
      msg.logMonoTime = emitted_ns + MS
      req = msg.init(REQUEST_SERVICE)
      req.direction = 1
      req.requestId = emitted_ns
      req.emittedNs = emitted_ns
      req.startedNs = emitted_ns - 70 * MS
      return consumer.update(can_ns, self.cs.as_reader(), self.cc.as_reader(), parse_swipe_request(msg.outbackCruiseRequest, msg.valid))

    emitted_ns = route_start + 100 * MS
    accepted = replay_request(emitted_ns, emitted_ns + 20 * MS)
    self.assertEqual(accepted.direction, 1)
    emitted_ns += 100 * MS
    expired = replay_request(emitted_ns, emitted_ns + REQUEST_MAX_AGE_NS + MS)
    self.assertIn("stale", expired.reasons)
    self.assertIsNone(expired.direction)

  def test_card_step_passes_readiness_and_initialization_every_tick(self):
    from openpilot.selfdrive.car.card import Car

    class Consumer:
      def __init__(self):
        self.calls = []

      def update(self, now_ns, cs, cc, request, *, car_control_ready=True, initialized=True):
        self.calls.append((request, car_control_ready, initialized))
        return SwipeDecision(1)

    for updated, alive, valid, initialized in ((False, True, True, True), (True, False, True, True),
                                               (True, True, False, True), (True, True, True, False),
                                               (True, True, True, True)):
      with self.subTest(updated=updated, alive=alive, valid=valid, initialized=initialized):
        consumer = Consumer()
        controller = CardController()
        controls_updates = []
        car = object.__new__(Car)
        car.sm = CardSubMaster(updated=updated, alive=alive, valid=valid, initialized=initialized)
        car.outback_swipe = consumer
        car.CI = SimpleNamespace(CC=controller)
        car.CP = SimpleNamespace(passive=False)
        car.can_log_mono_time = 0
        car.CC_prev = None
        car.CS_prev = None
        car.CS_SP_prev = None
        car.initialized_prev = False
        car.state_update = lambda: (None, None, None)
        car.state_publish = lambda *args: None
        car.controls_update = lambda *args, controls_updates=controls_updates: controls_updates.append(args)

        car.step()

        ready = updated and alive and valid
        self.assertEqual(consumer.calls, [(None, ready, initialized)])
        self.assertEqual(controller.directions, [1] if ready and initialized else [])
        self.assertEqual(controller.discards, 0 if ready else 1)
        self.assertEqual(len(controls_updates), 1 if initialized else 0)

  def test_card_step_real_consumer_outage_and_recovery(self):
    import openpilot.selfdrive.car.card as card_module
    from openpilot.selfdrive.car.card import Car

    for outage in ("dead", "invalid"):
      with self.subTest(outage=outage):
        cs = vehicle_state()
        sm = CardSubMaster()
        controller = CardController()
        consumer = SwipeRequestConsumer()
        decisions = []
        original_update = consumer.update

        def observing_update(*args, original_update=original_update, decisions=decisions, **kwargs):
          decision = original_update(*args, **kwargs)
          decisions.append(decision)
          return decision

        consumer.update = observing_update
        clock = {'now_ns': self.now}

        car = object.__new__(Car)
        car.sm = sm
        car.outback_swipe = consumer
        car.CI = SimpleNamespace(CC=controller)
        car.CP = SimpleNamespace(passive=False)
        car.can_log_mono_time = 0
        car.CC_prev = None
        car.CS_prev = None
        car.CS_SP_prev = None
        car.initialized_prev = False
        car.state_update = lambda cs=cs: (cs, None, None)
        car.state_publish = lambda *args: None
        car.controls_update = lambda *args: None

        def request_msg(emitted_ns):
          msg = log.Event.new_message()
          msg.valid = True
          req = msg.init(REQUEST_SERVICE)
          req.direction = 1
          req.requestId = emitted_ns
          req.emittedNs = emitted_ns
          req.startedNs = emitted_ns - 70 * MS
          return msg

        def tick(msg=None, *, updated=True, alive=True, valid=True, clock=clock, sm=sm, car=car):
          clock['now_ns'] += 100 * MS
          sm.set_car_control(updated=updated, alive=alive, valid=valid)
          sm.set_request(msg)
          car.step()

        with mock.patch.object(card_module, "REPLAY", False), \
             mock.patch.object(card_module, "time", SimpleNamespace(monotonic_ns=lambda clock=clock: clock['now_ns'])):
          tick()  # session starts eligible
          emitted_ns = clock['now_ns'] + 80 * MS
          tick(request_msg(emitted_ns))
          accepted_now = clock['now_ns']
          self.assertEqual(decisions[-1].direction, 1)
          self.assertEqual(controller.requests, [(1, accepted_now)])
          self.assertEqual(controller.request_id, emitted_ns)
          self.assertEqual(controller.discards, 0)

          # A missing (shorter than SubMaster's 100ms alive tolerance) or invalid
          # carControl sample breaks eligibility even on a no-request tick.
          if outage == "dead":
            tick(updated=False)
          else:
            tick(valid=False)
          outage_time = clock['now_ns']
          self.assertEqual(controller.discards, 1)
          self.assertEqual(decisions[-1].reasons, ())

          tick()  # recovery establishes a new eligible epoch
          tick(request_msg(outage_time))
          self.assertIsNone(decisions[-1].direction)
          self.assertIn("before_engagement", decisions[-1].reasons)
          self.assertNotIn("control_not_ready", decisions[-1].reasons)
          self.assertEqual(controller.requests, [(1, accepted_now)])

          fresh_ns = clock['now_ns'] + 80 * MS
          tick(request_msg(fresh_ns))
          self.assertEqual((decisions[-1].direction, decisions[-1].reasons), (1, ()))
          self.assertEqual(controller.requests, [(1, accepted_now), (1, clock['now_ns'])])
          self.assertEqual(controller.discards, 1)

  def test_card_step_replay_timing_and_recorded_request(self):
    import openpilot.selfdrive.car.card as card_module
    from openpilot.selfdrive.car.card import Car

    def can_event(log_ns):
      msg = log.Event.new_message(valid=True, logMonoTime=log_ns)
      frame = msg.init('can', 1)[0]
      frame.address = 0
      frame.dat = b'\x00'
      frame.src = 0
      return msg.to_bytes()

    def recorded_request(emitted_ns):
      msg = log.Event.new_message(valid=True, logMonoTime=emitted_ns + 5 * MS)
      req = msg.init(REQUEST_SERVICE)
      req.direction = 1
      req.requestId = emitted_ns
      req.emittedNs = emitted_ns
      req.startedNs = emitted_ns - 70 * MS
      with log.Event.from_bytes(msg.to_bytes()) as event:
        return event

    route_start = 5_000_000_000
    emitted_ns = route_start + 100 * MS
    can_ns = emitted_ns + 20 * MS
    cs = vehicle_state()
    sm = CardSubMaster()
    controller = CardController()
    consumer = SwipeRequestConsumer()
    recorded = []
    original_update = consumer.update

    def observing_update(now_ns, state, cc, request=None, **kwargs):
      recorded.append((now_ns, request))
      return original_update(now_ns, state, cc, request, **kwargs)

    consumer.update = observing_update

    def fail_host_clock():
      raise AssertionError("REPLAY card step used host monotonic clock")

    car = object.__new__(Car)
    car.can_sock = None
    car.sm = sm
    car.outback_swipe = consumer
    car.CI = SimpleNamespace(update=lambda can_list: (cs, structs.CarStateSP()), CC=controller)
    car.RI = SimpleNamespace(update=lambda can_list: None)
    car.CP = SimpleNamespace(passive=False)
    car.CC_prev = SimpleNamespace(enabled=False)
    car.CS_prev = cs
    car.CS_SP_prev = None
    car.initialized_prev = True
    car.is_metric = True
    car.v_cruise_helper = SimpleNamespace(v_cruise_kph=0., v_cruise_cluster_kph=0.,
                                          update_speed_limit_assist=lambda *args: None,
                                          update_v_cruise=lambda *args: None,
                                          initialize_v_cruise=lambda *args: None)
    car.state_publish = lambda *args: None
    car.controls_update = lambda *args: None

    car.CP.carFingerprint = "SUBARU_OUTBACK"
    car.can_rcv_cum_timeout_counter = 0
    current_can = [can_event(route_start)]
    with mock.patch.object(card_module, "REPLAY", True), \
         mock.patch.object(card_module, "time", SimpleNamespace(monotonic_ns=fail_host_clock)), \
         mock.patch.object(card_module.messaging, "drain_sock_raw", side_effect=lambda *args, **kwargs: list(current_can)):
      sm.set_request(None)
      car.step()
      self.assertEqual(consumer.started_ns, route_start)

      recorded_msg = recorded_request(emitted_ns)
      current_can[:] = [can_event(emitted_ns - 10 * MS), can_event(can_ns)]
      sm.set_request(recorded_msg)
      car.step()

      self.assertEqual(car.can_log_mono_time, can_ns)
      self.assertEqual(recorded[-1], (can_ns, gesture(1, emitted_ns)))

      # carControl is current even though CAN has stopped advancing.
      current_can.clear()
      sm.set_request(recorded_request(can_ns))
      car.step()
      self.assertEqual(cs.canTimeNs, 0)
      self.assertIsNone(consumer.epoch_started_ns)

      cs.canTimeNs = can_ns + 100 * MS
      cs.esDistanceTsNanos = cs.cruiseControlTsNanos = cs.esDashStatusTsNanos = cs.outbackDriverInputsTsNanos = cs.canTimeNs
      current_can[:] = [can_event(cs.canTimeNs)]
      sm.set_request(recorded_request(can_ns + MS))
      car.step()
      self.assertEqual(consumer.epoch_started_ns, cs.canTimeNs)

    self.assertEqual(controller.requests, [(1, can_ns)])
    self.assertEqual(controller.discards, 0)

  def test_stalled_consumer_breaks_eligibility(self):
    self.update()
    self.now += 300 * MS
    self.assertIn("before_engagement", self.update(gesture(1, self.now - 25 * MS)).reasons)
    self.assertEqual(self.send().direction, 1)

  def test_gesture_must_start_after_recovery(self):
    for blocker in ("brakePressed", "outbackSwipeInterrupted", "control"):
      with self.subTest(blocker=blocker):
        self.update()
        start = self.now + MS
        self.now += 150 * MS
        if blocker != "control":
          setattr(self.cs, blocker, True)
        self.update(car_control_ready=blocker != "control")
        if blocker != "control":
          setattr(self.cs, blocker, False)
        self.now += 10 * MS
        self.update()
        self.now += 340 * MS
        self.assertIn("before_engagement", self.update(make_swipe_request(1, self.now, start)).reasons)
        self.assertEqual(self.send().direction, 1)

  def test_legacy_request_without_touch_down_is_ineligible(self):
    self.update()
    self.now += 100 * MS
    msg = log.Event.new_message()
    req = msg.init(REQUEST_SERVICE)
    req.direction = 1
    req.requestId = req.emittedNs = self.now
    self.assertEqual(self.update(parse_swipe_request(req)).reasons, ("invalid_start",))

  def test_invalid_gesture_start(self):
    self.update()
    self.now += 100 * MS
    for start in (0, self.now + 1, self.now - 59 * MS, self.now - 751 * MS):
      self.assertEqual(self.update(make_swipe_request(1, self.now, start)).reasons, ("invalid_start",))
    self.assertEqual(self.update(gesture(1, self.now)).direction, 1)

  def test_partial_feedback_outage_breaks_epoch(self):
    for field in ("outbackDriverInputsTsNanos", "esDashStatusTsNanos", "esDistanceTsNanos", "cruiseControlTsNanos"):
      with self.subTest(field=field):
        self.cs.canTimeNs = 10**9
        self.cs.esDistanceTsNanos = self.cs.cruiseControlTsNanos = self.cs.esDashStatusTsNanos = self.cs.outbackDriverInputsTsNanos = self.cs.canTimeNs
        setattr(self.cs, field, self.cs.canTimeNs - 150 * MS)
        self.update()
        self.assertEqual(self.send().direction, 1)
        for bad in (0, self.cs.canTimeNs + 1, self.cs.canTimeNs - 150 * MS - 1):
          setattr(self.cs, field, bad)
          self.assertIn("invalid_can", self.send().reasons)
        delayed = gesture(1, self.now)
        setattr(self.cs, field, self.cs.canTimeNs)
        self.now += 100 * MS
        self.assertIn("before_engagement", self.update(delayed).reasons)
        self.assertEqual(self.send().direction, 1)

  def test_request_schema_and_service(self):
    self.assertIn(REQUEST_SERVICE, SERVICE_LIST)
    msg = log.Event.new_message()
    req = msg.init(REQUEST_SERVICE)
    req.direction = -1
    req.requestId = 1234
    req.emittedNs = 1234
    req.startedNs = 1000
    parsed = parse_swipe_request(msg.outbackCruiseRequest)
    self.assertEqual((parsed.direction, parsed.request_id, parsed.emitted_ns), (-1, 1234, 1234))
    self.assertEqual(parsed, make_swipe_request(-1, 1234, 1000))
