from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import DEFAULT, MagicMock, patch

from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.mici.onroad import augmented_road_view
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.car.outback_swipe import REQUEST_SERVICE, SwipeRequest
from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app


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
  return SimpleNamespace(cruiseState=cruise, canValid=True, canTimeout=False, standstill=False, vEgo=12.,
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
def _constructed_view():
  with (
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
    request = SwipeRequest(1, emitted_ns, emitted_ns)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=None, car_control=car_control)

    with _constructed_view() as view:
      # A running subscriber polls after the publisher starts, without requiring a warmup publication.
      assert sub_sock.receive(non_blocking=True) is None
      view._preview_enabled = True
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

      make_request.assert_called_once_with(1, None, False, emitted_ns, car_control)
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
            view._swipe.update = MagicMock(return_value=1)
            with (
              patch.multiple(ui_state, sm=sm, is_metric=False),
              patch.object(ui_state, "_started_frame", 0),
              patch.object(gui_app, "_mouse_events", []),
              patch.object(augmented_road_view.rl, "get_time", return_value=20.0),
              patch.object(augmented_road_view, "make_preview_request") as make_request,
              patch.object(augmented_road_view.cloudlog, "info") as log_info,
            ):
              view._handle_mouse_event(event)

            pub_master.assert_called_once_with([REQUEST_SERVICE])
            pub_master.return_value.send.assert_not_called()
            make_request.assert_not_called()
            label = view._preview_label.set_text.call_args.args[0]
            assert "Preview UP" in label
            log_info.assert_called_once_with(f"outback_swipe_preview {label}")

  def test_valid_car_control_publishes_original_timestamp(self):
    emitted_ns = 12_345_678_901
    event = _release_event(emitted_ns)
    car_control = SimpleNamespace(cruiseControl=SimpleNamespace(cancel=False))
    sm = _mock_sm(car_state=_vehicle_state(), car_control=car_control)
    with patch.object(messaging, "PubMaster") as pub_master:
      with _constructed_view() as view:
        view._preview_enabled = True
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
          patch.object(augmented_road_view.cloudlog, "info") as log_info,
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
        label = view._preview_label.set_text.call_args.args[0]
        assert label == "Preview UP · 30 to 35 mph"
        log_info.assert_called_once_with(f"outback_swipe_preview {label}")
