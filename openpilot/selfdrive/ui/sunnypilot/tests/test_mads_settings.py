"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from opendbc.car.subaru.values import CAR, SubaruFlags
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import mads_settings
from openpilot.system.ui.widgets.list_view import ToggleAction


class TestMadsSettings(OpenpilotTestCase):
  def test_outback_disables_cruise_engagement_without_overwriting_preferences(self):
    cp = SimpleNamespace(brand="subaru", carFingerprint=CAR.SUBARU_OUTBACK, flags=SubaruFlags.HAS_CRUISE_BUTTONS)
    layout = Mock()
    layout._mads_limited_settings.return_value = False
    main = layout._main_cruise_toggle.action_item = ToggleAction(initial_state=True)
    unified = layout._unified_engagement_toggle.action_item = ToggleAction(initial_state=True)
    with patch.object(mads_settings, "ui_state") as state:
      state.CP = cp
      state.params.get_bool.side_effect = {"MadsMainCruiseAllowed": True, "MadsUnifiedEngagementMode": False}.__getitem__
      mads_settings.MadsSettingsLayout._update_toggles(layout)
      assert not main.enabled and not unified.enabled
      assert not main.get_state() and not unified.get_state()
      assert not state.params.mock_calls
      assert layout._steering_mode.action_item.set_enabled_buttons.call_args.args == (None,)

      cp.flags = 0
      mads_settings.MadsSettingsLayout._update_toggles(layout)
      assert main.enabled and unified.enabled
      assert main.get_state() and not unified.get_state()
