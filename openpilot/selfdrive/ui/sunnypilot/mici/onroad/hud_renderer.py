"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.speed_limit import limit_sign
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._sp_engaged: bool = False

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()

    sp_engaged = ui_state.engaged
    if sp_engaged != self._sp_engaged:
      self._chestnut_fade_time = rl.get_time() if sp_engaged else 0
    self._sp_engaged = sp_engaged

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    self._draw_limit(rect)
    self.blind_spot_indicators.render(rect)

  def _draw_limit(self, rect: rl.Rectangle) -> None:
    # Leave the upper left to MAX and driver monitoring, and the right edge to the confidence indicator.
    if not self._can_draw_top_icons or (self.is_cruise_set and self.drawing_top_icons()) or rect.width < 240:
      return
    sign = limit_sign(ui_state, self.speed)
    if sign is None:
      return
    x, y = rect.x + rect.width - 124, rect.y + 14
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, 78, 76), 0.22, 8, rl.WHITE)
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x + 3, y + 3, 72, 70), 0.17, 8, 2, rl.BLACK)
    ink = rl.Color(195, 24, 24, 255) if sign.warning else rl.BLACK
    label = tr("AHEAD") if sign.ahead else tr("LIMIT")
    for text, size, top in ((label, 18, 7), (str(sign.value), 46, 24)):
      width = measure_text_cached(self._font_bold, text, size).x
      if width > 64:
        size = max(1, int(size * 64 / width))
        width = measure_text_cached(self._font_bold, text, size).x
      rl.draw_text_ex(self._font_bold, text, rl.Vector2(x + (78 - width) / 2, y + top), size, 0, ink)
