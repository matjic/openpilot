from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import DEFAULT, MagicMock, patch

from opendbc.car.subaru.values import CAR, SubaruFlags, SubaruSafetyFlags
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.mici.onroad import augmented_road_view
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.car.outback_swipe import REQUEST_SERVICE, SwipeRequest
from openpilot.system.ui.lib.application import MouseEvent, MousePos, MouseState, gui_app
from openpilot.system.ui.lib.scroll_panel2 import GuiScrollPanel2
from openpilot.system.ui.widgets import Widget


_VIEW_DEPENDENCIES = (
  "BookmarkIcon", "UnifiedLabel", "NavigationPanel", "ModelRenderer", "HudRenderer", "LongIndicator",
  "AlertRenderer", "DriverStateRenderer", "StatusFade", "ConfidenceBall",
)


def _camera_view_init(view, *_args):
  # CameraView.__del__ only needs these containers when graphics are mocked out.
  view._clients = {}
  view.available_streams = set()
  view._touch_valid_callback = None


def _release_event(emitted_ns):
  return MouseEvent(MousePos(0, 0), 0, False, True, False, emitted_ns / 1e9)


def _swipe_gesture():
  return (
    MouseEvent(MousePos(100, 300), 0, True, False, True, 12.5),
    MouseEvent(MousePos(100, 120), 0, False, False, True, 12.65),
    MouseEvent(MousePos(100, 100), 0, False, True, False, 13.0),
  )


def _vehicle_state():
  cruise = SimpleNamespace(enabled=True, available=True, standstill=False, nonAdaptive=False,
                           speedCluster=30 * CV.MPH_TO_MS, speedClusterMetric=False)
  return SimpleNamespace(cruiseState=cruise, canValid=True, canTimeNs=1, outbackDriverInputsTsNanos=1,
                         esDistanceTsNanos=1, cruiseControlTsNanos=1, esDashStatusTsNanos=1,
                         outbackSwipeInterrupted=False, canTimeout=False, standstill=False, vEgo=12.,
                         buttonEvents=[], brakeHoldActive=False, parkingBrake=False, brakePressed=False,
                         gasPressed=False, accFaulted=False)


def _mock_sm(*, car_state=None, car_control=None, car_state_received=True, car_control_received=True,
             car_state_alive=True, car_state_valid=True, car_control_alive=True, car_control_valid=True,
             car_control_updated=True):
  sm = MagicMock()
  alive = {"carState": car_state_alive, "carControl": car_control_alive}
  valid = {"carState": car_state_valid, "carControl": car_control_valid}
  received = {"carState": car_state_received, "carControl": car_control_received}
  updated = {"carState": True, "carControl": car_control_updated}
  sm.alive = alive
  sm.valid = valid
  sm.updated = updated
  sm.recv_frame = {service: int(seen) for service, seen in received.items()}
  sm.all_checks.side_effect = lambda services=None: all(alive[s] and valid[s] for s in (services or alive))
  sm.__getitem__.side_effect = lambda service: {"carState": car_state, "carControl": car_control}[service]
  return sm


@contextmanager
def _constructed_view(*, swipe=True):
  flags = SubaruSafetyFlags.GEN2 | SubaruSafetyFlags.OUTBACK_LKAS
  if swipe:
    flags |= SubaruSafetyFlags.OUTBACK_SWIPE
  cp = SimpleNamespace(carFingerprint=CAR.SUBARU_OUTBACK, flags=SubaruFlags.HAS_CRUISE_BUTTONS,
                       safetyConfigs=[SimpleNamespace(safetyParam=flags)])
  with (
    patch.object(ui_state, "CP", cp),
    patch.object(augmented_road_view.CameraView, "__init__", _camera_view_init),
    patch.object(gui_app, "texture", return_value=MagicMock()),
    patch.multiple(augmented_road_view, **dict.fromkeys(_VIEW_DEPENDENCIES, DEFAULT)),
  ):
    yield augmented_road_view.AugmentedRoadView()


class TestOutbackSwipePublisher(OpenpilotTestCase):
  def test_publisher_initialized_during_construction(self):
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        pub_master.assert_called_once_with([REQUEST_SERVICE])
        assert view._swipe_pm is pub_master.return_value

  def test_first_request_reaches_preconnected_subscriber(self):
    sub_sock = messaging.sub_sock(REQUEST_SERVICE, conflate=True, timeout=1000)
    emitted_ns = 12_345_678_901
    event = _release_event(emitted_ns)
    request = SwipeRequest(1, emitted_ns, emitted_ns, started_ns=12_000_000_000)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=None, car_control=car_control)

    with _constructed_view() as view:
      # A running subscriber polls after the publisher starts, without requiring a warmup publication.
      assert sub_sock.receive(non_blocking=True) is None
      view._preview_enabled = True
      view._swipe.start = SimpleNamespace(t=12.)
      view._swipe.update = MagicMock(return_value=1)
      with (
        patch.multiple(ui_state, sm=sm, is_metric=False),
        patch.object(ui_state, "received_since_started", return_value=True),
        patch.object(gui_app, "_mouse_events", []),
        patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
        patch.object(augmented_road_view, "preview_label", return_value="Preview UP"),
        patch.object(augmented_road_view, "make_preview_request", return_value=request) as make_request,
        patch.object(messaging, "PubMaster", side_effect=AssertionError("publisher created during first send")),
      ):
        view._handle_mouse_event(event)

      make_request.assert_called_once_with(1, None, False, emitted_ns, car_control, started_ns=12_000_000_000)
      received = messaging.recv_sock(sub_sock, wait=True)
      assert received is not None, "first request was not delivered to the preconnected subscriber"
      assert received.valid
      assert received.outbackCruiseRequest.direction == 1
      assert received.outbackCruiseRequest.requestId == emitted_ns
      assert received.outbackCruiseRequest.emittedNs == emitted_ns

  def test_suppresses_publication_without_current_valid_car_control(self):
    emitted_ns = 12_345_678_901
    event = _release_event(emitted_ns)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    cases = (
      ("missing", {"car_control_received": False}),
      ("dead", {"car_control_alive": False}),
      ("invalid", {"car_control_valid": False}),
      ("dead_gap", {"car_control_updated": False}),
    )
    for name, car_control_flags in cases:
      with self.subTest(car_control=name):
        sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control, **car_control_flags)
        with patch.object(messaging, "PubMaster") as pub_master:
          with _constructed_view() as view:
            view._preview_enabled = True
            view._swipe.start = SimpleNamespace(t=12.)
            view._swipe.update = MagicMock(return_value=1)
            with (
              patch.multiple(ui_state, sm=sm, is_metric=False),
              patch.object(ui_state, "_started_frame", 0),
              patch.object(gui_app, "_mouse_events", []),
              patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
              patch.object(augmented_road_view, "make_preview_request") as make_request,
              patch.object(augmented_road_view.cloudlog, "event") as trace,
            ):
              view._handle_mouse_event(event)

            pub_master.assert_called_once_with([REQUEST_SERVICE])
            pub_master.return_value.send.assert_not_called()
            make_request.assert_not_called()
            label = view._preview_label.set_text.call_args.args[0]
            assert "Preview UP" in label
            trace.assert_called_once_with("outback_swipe", stage="preview", request_id=emitted_ns, direction=1, label=label, blocked=True)

  def test_valid_car_control_publishes_original_timestamp(self):
    emitted_ns = 12_345_678_901
    event = _release_event(emitted_ns)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
        view._swipe.start = SimpleNamespace(t=12.)
        view._swipe.update = MagicMock(return_value=1)
        with (
          patch.multiple(ui_state, sm=sm, is_metric=False),
          patch.object(ui_state, "_started_frame", 0),
          patch.object(gui_app, "_mouse_events", []),
          patch.object(augmented_road_view.rl, "get_time", return_value=99.0),
          patch.object(augmented_road_view, "preview_label", return_value="Preview UP"),
        ):
          view._handle_mouse_event(event)

      pub_master.assert_called_once_with([REQUEST_SERVICE])
      pub_master.return_value.send.assert_called_once()
      service, msg = pub_master.return_value.send.call_args.args
      assert service == REQUEST_SERVICE
      assert msg.valid
      assert msg.outbackCruiseRequest.direction == 1
      assert msg.outbackCruiseRequest.requestId == emitted_ns
      assert msg.outbackCruiseRequest.emittedNs == emitted_ns

  def test_touch_ownership_loss_cancels_pending_swipe(self):
    down, move, release = _swipe_gesture()
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
        with (
          patch.multiple(ui_state, sm=sm, is_metric=False),
          patch.object(ui_state, "_started_frame", 0),
          patch.object(gui_app, "_mouse_events", []),
          patch.object(view, "_touch_valid", return_value=True),
          patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
          patch.object(augmented_road_view, "make_preview_request") as make_request,
        ):
          view._handle_mouse_event(down)
          view._handle_mouse_event(move)
          assert view._swipe.start is not None
          with (
            patch.object(view, "_touch_valid", return_value=False),
            patch.multiple(ui_state, panda_type=augmented_road_view.log.PandaState.PandaType.unknown,
                           ignition=False, started=False),
          ):
            view._update_state()
          assert view._swipe.start is None
          view._handle_mouse_event(release)

        make_request.assert_not_called()
        pub_master.return_value.send.assert_not_called()

  def test_secondary_finger_in_global_events_cancels_pending_swipe(self):
    down, move, release = _swipe_gesture()
    secondary = MouseEvent(MousePos(200, 200), 1, True, False, True, 12.7)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
        with (
          patch.multiple(ui_state, sm=sm, is_metric=False),
          patch.object(ui_state, "_started_frame", 0),
          patch.object(gui_app, "_mouse_events", []),
          patch.object(view, "_touch_valid", return_value=True),
          patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
          patch.object(augmented_road_view, "make_preview_request") as make_request,
        ):
          view._handle_mouse_event(down)
          view._handle_mouse_event(move)
          assert view._swipe.start is not None
          with (
            patch.object(gui_app, "_mouse_events", [secondary]),
            patch.multiple(ui_state, panda_type=augmented_road_view.log.PandaState.PandaType.unknown,
                           ignition=False, started=False),
          ):
            view._update_state()
          assert view._swipe.start is None
          view._handle_mouse_event(release)

        make_request.assert_not_called()
        pub_master.return_value.send.assert_not_called()

  def test_secondary_slot_event_rejected_before_recognition(self):
    down, move, release = _swipe_gesture()
    secondary = MouseEvent(MousePos(200, 200), 1, True, False, True, 12.7)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
        with (
          patch.multiple(ui_state, sm=sm, is_metric=False),
          patch.object(ui_state, "_started_frame", 0),
          patch.object(gui_app, "_mouse_events", []),
          patch.object(view, "_touch_valid", return_value=True),
          patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
          patch.object(augmented_road_view, "make_preview_request") as make_request,
        ):
          view._handle_mouse_event(down)
          view._handle_mouse_event(move)
          assert view._swipe.start is not None
          with patch.object(view._swipe, "update", return_value=1) as update:
            view._handle_mouse_event(secondary)
          update.assert_not_called()
          assert view._swipe.start is None
          view._handle_mouse_event(release)

        make_request.assert_not_called()
        pub_master.return_value.send.assert_not_called()

  def test_poll_cannot_split_primary_release_and_secondary_press(self):
    mouse = MouseState()
    def position(slot):
      if slot == 1:
        self.assertEqual(mouse.get_events(), [])
      return MousePos(100, 100)
    with patch.multiple(augmented_road_view.rl, get_touch_position=position, is_mouse_button_pressed=lambda i: i == 1,
                        is_mouse_button_released=lambda i: i == 0, is_mouse_button_down=lambda i: i == 1):
      mouse._handle_mouse_event()
    events = mouse.get_events()
    self.assertEqual([(e.slot, e.left_released, e.left_pressed) for e in events], [(0, True, False), (1, False, True)])

  def test_parent_scroll_panel_release_coordinates(self):
    sm = _mock_sm(car_state=_vehicle_state(), car_control=SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False)))
    for horizontal in (False, True):
      panel = GuiScrollPanel2(horizontal=True)
      down, move, release = _swipe_gesture()
      if horizontal:
        move = move._replace(pos=MousePos(170, 120))
      release = release._replace(pos=MousePos(0, 0))
      with (
        self.subTest(horizontal=horizontal),
        patch.object(messaging, "PubMaster") as publisher,
        _constructed_view() as view,
        patch.multiple(ui_state, sm=sm, is_metric=False, _started_frame=0),
        patch.object(view, "_touch_valid", side_effect=panel.is_touch_valid),
        patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
      ):
        view._preview_enabled = True
        for event in (down, move, release):
          with patch.object(gui_app, "_mouse_events", [event]):
            panel.update(augmented_road_view.rl.Rectangle(0, 0, 500, 400), 1000)
            view._handle_mouse_event(event)
        self.assertEqual(publisher.return_value.send.call_count, 0 if horizontal else 1)

  def test_blocked_gesture_cannot_publish_or_click_home(self):
    for blocked_index in (0, 1):
      cs = _vehicle_state()
      sm = _mock_sm(car_state=cs, car_control=SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False)))
      with (
        self.subTest(blocked_index=blocked_index),
        patch.object(messaging, "PubMaster") as publisher,
        _constructed_view() as view,
        patch.multiple(ui_state, sm=sm, is_metric=False, _started_frame=0),
        patch.object(augmented_road_view.CameraView, "_handle_mouse_release") as click,
        patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
      ):
        view._preview_enabled = True
        view._bookmark_icon.interacting.return_value = False
        for i, event in enumerate(_swipe_gesture()):
          cs.brakePressed = i == blocked_index
          view._handle_mouse_event(event)
        view._handle_mouse_release(event.pos)
        publisher.return_value.send.assert_not_called()
        click.assert_not_called()

  def test_cancelled_and_debounced_swipes_are_not_home_taps(self):
    sm = _mock_sm(car_state=_vehicle_state(), car_control=SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False)))
    with (
      patch.object(messaging, "PubMaster") as publisher,
      _constructed_view(swipe=False) as view,
      patch.multiple(ui_state, sm=sm, is_metric=False, _started_frame=0),
      patch.object(augmented_road_view.rl, "get_time", return_value=20.),
    ):
      Widget.__init__(view)
      view.set_rect(augmented_road_view.rl.Rectangle(0, 0, 500, 400))
      view._preview_enabled = True
      view._bookmark_icon.interacting.return_value = False
      home = MagicMock()
      view.set_click_callback(home)

      def dispatch(*events):
        with patch.object(gui_app, "_mouse_events", list(events)):
          view._process_mouse_events()

      down, move, release = _swipe_gesture()
      dispatch(down)
      dispatch(move, move._replace(slot=1, left_pressed=True))
      dispatch(release)
      for offset in (1., 1.65):
        for event in (down, move, release):
          dispatch(event._replace(t=event.t + offset))
      home.assert_not_called()
      publisher.return_value.send.assert_not_called()
      dispatch(down._replace(t=16.), release._replace(t=16.1, pos=down.pos))
      home.assert_called_once()

  def test_without_swipe_flag_only_previews(self):
    sm = _mock_sm(car_state=_vehicle_state(), car_control=SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False)))
    with (
      patch.object(messaging, "PubMaster") as publisher,
      _constructed_view(swipe=False) as view,
      patch.multiple(ui_state, sm=sm, is_metric=False, _started_frame=0),
      patch.object(view, "_touch_valid", return_value=True),
      patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
    ):
      view._preview_enabled = True
      for event in _swipe_gesture():
        view._handle_mouse_event(event)
      view._preview_label.set_text.assert_called_with("Preview UP · 30 to 35 mph")
      publisher.return_value.send.assert_not_called()

  def test_stationary_secondary_touch_before_swipe(self):
    sm = _mock_sm(car_state=_vehicle_state(), car_control=SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False)))
    with (
      patch.object(messaging, "PubMaster") as publisher,
      _constructed_view() as view,
      patch.multiple(ui_state, sm=sm, is_metric=False, _started_frame=0),
      patch.object(gui_app, "_mouse_events", []),
      patch.object(gui_app, "held_touch_slots", set()),
      patch.object(gui_app, "_last_mouse_event", None),
      patch.object(view, "_touch_valid", return_value=True),
      patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
    ):
      view._preview_enabled = True
      for held in (True, False):
        gui_app._mouse_events = [MouseEvent(MousePos(200, 200), 1, held, not held, held, 12.0)]
        gui_app._track_touch_slots()
        for event in _swipe_gesture():
          gui_app._mouse_events = [event]
          gui_app._track_touch_slots()
          view._handle_mouse_event(event)
        self.assertEqual(publisher.return_value.send.call_count, 0 if held else 1)

  def test_normal_primary_swipe_still_publishes(self):
    down, move, release = _swipe_gesture()
    emitted_ns = int(release.t * 1e9)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
        with (
          patch.multiple(ui_state, sm=sm, is_metric=False),
          patch.object(ui_state, "_started_frame", 0),
          patch.object(gui_app, "_mouse_events", []),
          patch.object(view, "_touch_valid", return_value=True),
          patch.object(augmented_road_view.rl, "get_time", return_value=99.0),
          patch.object(augmented_road_view.cloudlog, "event") as trace,
        ):
          view._handle_mouse_event(down)
          view._handle_mouse_event(move)
          with patch.multiple(ui_state, panda_type=augmented_road_view.log.PandaState.PandaType.unknown,
                              ignition=False, started=False):
            view._update_state()
          assert view._swipe.start is not None
          view._handle_mouse_event(release)

        pub_master.return_value.send.assert_called_once()
        service, msg = pub_master.return_value.send.call_args.args
        assert service == REQUEST_SERVICE
        assert msg.valid
        assert msg.outbackCruiseRequest.direction == 1
        assert msg.outbackCruiseRequest.requestId == emitted_ns
        assert msg.outbackCruiseRequest.emittedNs == emitted_ns
        assert msg.outbackCruiseRequest.startedNs == int(down.t * 1e9)
        assert view._preview_label.set_text.call_args.args[0] == "Request sent · UP"
        label = view._preview_label.set_text.call_args_list[-2].args[0]
        assert label == "Preview UP · 30 to 35 mph"
        trace.assert_called_once_with("outback_swipe", stage="preview", request_id=emitted_ns, direction=1, label=label, blocked=False)
