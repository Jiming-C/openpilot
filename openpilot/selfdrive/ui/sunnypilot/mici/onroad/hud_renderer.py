"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.sunnypilot.onroad.manual_gauge import ManualGauge
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.speed_mode import SpeedMode


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._sp_engaged: bool = False
    self.manual_gauge = ManualGauge()
    self.speed_mode = SpeedMode()

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()
    self.manual_gauge.update()

    sp_engaged = ui_state.engaged
    if sp_engaged != self._sp_engaged:
      self._chestnut_fade_time = rl.get_time() if sp_engaged else 0
    self._sp_engaged = sp_engaged

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    # the gauge lays a scrim over the camera feed, and the blind-spot indicators have no
    # engagement gate, so they go on top of it rather than under it
    self.manual_gauge.render(rect)
    gauge = 0.0 if self.manual_gauge.in_intro else self.manual_gauge.road_cover
    self.speed_mode.render_icon(rect, gauge)
    self.blind_spot_indicators.render(rect)

  def blanks_road_view(self) -> bool:
    return self.manual_gauge.covers_road

  def side_panel_hidden(self) -> float:
    return self.manual_gauge.road_cover

  def handle_tap(self, pos) -> bool:
    return self.speed_mode.handle_tap(pos)

  def render_takeover(self, rect: rl.Rectangle) -> bool:
    self.speed_mode.update()
    return self.speed_mode.render_switching(rect)

  @property
  def restarting(self) -> bool:
    return self.speed_mode.switching
