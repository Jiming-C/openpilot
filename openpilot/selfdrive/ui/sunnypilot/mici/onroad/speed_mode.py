"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Who runs the speed on this Honda, and one button to change it while driving.

Honda's camera sends its cruise and its emergency braking in one message, so openpilot can only run the speed by
blocking both. That makes two modes: Honda runs the speed with its emergency braking on, or openpilot does with it off.

The mode is read once, when openpilot starts, so changing it restarts openpilot. In the restarts logged on this car the
comma let go of the car's network at once, Honda's own camera drove it for about 8 s, then openpilot was back. Steering is
gone for that long, which is why this only works with steering and cruise both off.

Hold CANCEL on the wheel. Going to openpilot turns the emergency braking off, so that way there are a few seconds to hold
it again, or tap the screen, and call it off. Going back to Honda starts at once.

Not the distance button: Honda's manual gives holding it for a second to swapping adaptive cruise for plain cruise, which
does not follow the car ahead, and the way back is the same hold. For CANCEL it lists only a press, to cancel cruise.
"""
import raylib_nb as rl

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.mici.onroad.long_indicator import LongIndicator
from openpilot.selfdrive.ui.sunnypilot.onroad.manual_gauge import (BAR_BOTTOM, BAR_H, GROW_INSET, MARGIN_X, TRACK_ALPHA, WHEEL_GAP_BIG,
                                                                    WHEEL_H_BIG, WHEEL_W_BIG, WHEEL_Y_BIG)
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos

ThermalStatus = log.DeviceState.ThermalStatus

COUNTDOWN_T = 3.0     # s to call it off, only when the emergency braking is about to go
OFF_T = 1.0           # s, everything has to be off this long before a hold counts: longer than the hold itself, so the
                      # CANCEL that turns cruise off can never go on to switch
UNSEEN_T = 0.5        # s, a countdown nobody could see (another page was up) is dropped, not resumed
EXPECTED_T = 10.0     # s, tap to openpilot ready again: 9.3-9.5 in the logged restarts
GIVE_UP_T = 25.0      # s, then hand the screen back so "openpilot can't start" can show
MIN_T = 2.0           # s, the old session is still up at first, and must not read as the new one

NOT_DRIVING = ("silent", "noOutput", "elm327")   # panda modes before openpilot has taken over

AMBER = rl.Color(251, 191, 36, 255)
WHITE = rl.Color(255, 255, 255, 255)
BLACK = rl.Color(0, 0, 0, 255)

# On the gear screen: the icon strip's own car and distance bars, which it shows in place of Honda's dial when openpilot
# runs the speed. The strip is hidden there, so this is the only sign of it. The driver asked for the icon and no words.
ICON_W = 60
ICON_GAP = 28         # to the wheels, which it sits level with
ICON_MID = 120        # where the strip draws the middle of it

# The countdown and the restart are one screen that uses the rev bar's own place: it drains, then fills, then it is the
# rev bar again.
TEXT_X = 24
TITLE_Y, TITLE_SIZE = 62, 36
HINT_Y, HINT_SIZE = 112, 22
FADE_T = 0.18


def _alpha(c: rl.Color, a: float) -> rl.Color:
  return rl.Color(c.r, c.g, c.b, int(255 * min(1.0, max(0.0, a))))


def _text(weight: FontWeight, text: str, x: float, y: float, size: int, color: rl.Color) -> None:
  rl.draw_text_ex(gui_app.font(weight), text, rl.Vector2(x, y), size, 0, color)


class SpeedMode:
  def __init__(self):
    self._switch_t: float | None = None
    self._target = False
    self._countdown_t: float | None = None
    self._seen_t = 0.0
    self._off_t: float | None = None
    self._held = False
    self._icon = LongIndicator()
    self._screen_t: float | None = None   # since when the countdown and restart screen has been up

  # ---------------------------------------------------------------- state

  @property
  def available(self) -> bool:
    CP = ui_state.CP
    return CP is not None and CP.brand == "honda" and CP.alphaLongitudinalAvailable and not ui_state.is_release

  @property
  def openpilot_speed(self) -> bool:
    """What is running now, not what is set: the setting only takes effect after the restart."""
    if ui_state.started and ui_state.received_since_started("carParams"):
      return bool(ui_state.sm["carParams"].openpilotLongitudinalControl)
    return ui_state.CP is not None and bool(ui_state.CP.openpilotLongitudinalControl)

  @property
  def can_switch(self) -> bool:
    if not self.available or self.switching or not ui_state.started or ui_state.engaged:
      return False
    # all of these have to be known, not assumed
    if not all(ui_state.received_since_started(s) for s in ("carState", "selfdriveState", "selfdriveStateSP")):
      return False
    CS = ui_state.sm["carState"]
    if not CS.canValid or CS.cruiseState.enabled or CS.stockAeb or CS.stockFcw:
      return False
    # openpilot will not start again while this hot
    return ui_state.sm["deviceState"].thermalStatus < ThermalStatus.overheated

  @property
  def switching(self) -> bool:
    return self._switch_t is not None

  @property
  def counting_down(self) -> bool:
    return self._countdown_t is not None

  def switch(self, openpilot_speed: bool) -> bool:
    """Checked again here: cruise or steering may have come on during the countdown."""
    if not self.can_switch or openpilot_speed == self.openpilot_speed:
      return False
    cloudlog.event("speed mode switch", openpilot_speed=openpilot_speed, v_ego=float(ui_state.sm["carState"].vEgo))
    # in this order, and each on disk before the next: the restart is what reads the setting
    ui_state.params.put_bool("AlphaLongitudinalEnabled", openpilot_speed, block=True)
    ui_state.params.put_bool("OnroadCycleRequested", True, block=True)
    self._target = openpilot_speed
    self._switch_t = rl.get_time()
    return True

  def _press(self) -> None:
    """The one button."""
    if self.counting_down:
      self._countdown_t = None
    elif self.can_switch:
      if self.openpilot_speed:
        self.switch(False)
      else:
        self._countdown_t = self._seen_t = rl.get_time()

  def _update_wheel(self, now: float, unseen: bool) -> None:
    if not self.can_switch:
      self._off_t = None
    elif self._off_t is None or unseen:
      self._off_t = now
    held = bool(ui_state.sm["carStateSP"].cancelHeld)
    if held and not self._held and not unseen and self._off_t is not None and now - self._off_t >= OFF_T:
      self._press()
    self._held = held

  def update(self) -> None:
    now = rl.get_time()
    unseen = now - self._seen_t > UNSEEN_T
    if self._countdown_t is not None:
      if not self.can_switch or self.openpilot_speed or unseen:
        self._countdown_t = None
      elif now - self._countdown_t >= COUNTDOWN_T:
        self._countdown_t = None
        self.switch(True)
    self._update_wheel(now, unseen)
    self._seen_t = now

    if self._switch_t is None:
      return
    t = rl.get_time() - self._switch_t
    if t > GIVE_UP_T or (t > MIN_T and self._ready()):
      self._switch_t = None

  def _ready(self) -> bool:
    if not ui_state.started or not all(ui_state.received_since_started(s) for s in ("carParams", "carState", "selfdriveState", "pandaStates")):
      return False
    pandas = ui_state.sm["pandaStates"]
    return self.openpilot_speed == self._target and len(pandas) > 0 and str(pandas[0].safetyModel) not in NOT_DRIVING

  # ---------------------------------------------------------------- drawing

  def render_icon(self, rect: rl.Rectangle, fade: float) -> None:
    """On the gear screen, which is up exactly when nothing is engaged, and only while openpilot runs the speed."""
    if fade < 0.01 or not self.available or not self.openpilot_speed:
      return
    self._icon.set_should_draw(fade)
    self._icon.set_has_lead(bool(ui_state.sm["radarState"].leadOne.present))
    mid = rect.y + WHEEL_Y_BIG + WHEEL_H_BIG / 2
    wheels = rect.x + rect.width - MARGIN_X - GROW_INSET - 2 * WHEEL_W_BIG - WHEEL_GAP_BIG
    self._icon.render(rl.Rectangle(wheels - ICON_GAP - ICON_W, mid - ICON_MID, ICON_W, rect.height))

  def render_switching(self, rect: rl.Rectangle) -> bool:
    """Takes the whole screen for the countdown and the restart, which would otherwise say "start the car" at speed."""
    if self._switch_t is None and self._countdown_t is None:
      self._screen_t = None
      return False
    now = rl.get_time()
    if self._screen_t is None:
      self._screen_t = now
    counting = self._countdown_t is not None
    since = now - (self._countdown_t if counting else self._switch_t)
    rl.draw_rectangle_rec(rect, BLACK)

    x = rect.x + TEXT_X
    who = "openpilot" if counting or self._target else "Honda"
    _text(FontWeight.BOLD, f"Switching to {who}", x, rect.y + TITLE_Y, TITLE_SIZE, _alpha(WHITE, 0.95 * (now - self._screen_t) / FADE_T))
    if counting:
      _text(FontWeight.SEMI_BOLD, "Tap to stop", x, rect.y + HINT_Y, HINT_SIZE, _alpha(WHITE, 0.95 * since / FADE_T))
      frac, color = 1.0 - since / COUNTDOWN_T, AMBER
    else:
      frac, color = min(0.97, since / EXPECTED_T), WHITE

    bar = rl.Rectangle(rect.x + MARGIN_X, rect.y + rect.height - BAR_BOTTOM - BAR_H, rect.width - 2 * MARGIN_X, BAR_H)
    rl.draw_rectangle_rounded(bar, 1.0, 12, _alpha(WHITE, TRACK_ALPHA))
    if frac > 0.0:
      rl.draw_rectangle_rounded(rl.Rectangle(bar.x, bar.y, max(BAR_H, bar.width * frac), BAR_H), 1.0, 12, _alpha(color, 0.95))
    return True

  # ---------------------------------------------------------------- touch

  def handle_tap(self, _pos: MousePos) -> bool:
    """A tap anywhere calls the countdown off. True when it was for this, so the screen does not also "go home"."""
    if self.counting_down:
      self._press()
      return True
    return self.switching
