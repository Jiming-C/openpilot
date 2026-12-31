"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace as NS

from openpilot.cereal import log
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot.mici.onroad import speed_mode as sm_mod
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.speed_mode import SpeedMode, COUNTDOWN_T, GIVE_UP_T, MIN_T

ThermalStatus = log.DeviceState.ThermalStatus


class FakeParams:
  def __init__(self):
    self.writes = []

  def put_bool(self, key, value, block=False):
    self.writes.append((key, value, block))


class FakeUI:
  """A parked or moving Civic with nothing engaged, which is when the button works."""
  def __init__(self, op=False):
    self.started, self.is_release, self.missing = True, False, set()
    self.params = FakeParams()
    self.CP = NS(brand="honda", alphaLongitudinalAvailable=True, openpilotLongitudinalControl=op)
    self.sm = {
      "carParams": NS(openpilotLongitudinalControl=op),
      "carState": NS(canValid=True, stockAeb=False, stockFcw=False, vEgo=25.0, cruiseState=NS(enabled=False)),
      "selfdriveState": NS(enabled=False),
      "selfdriveStateSP": NS(mads=NS(enabled=False)),
      "carStateSP": NS(cancelHeld=False),
      "deviceState": NS(thermalStatus=ThermalStatus.ok),
      "pandaStates": [NS(safetyModel="hondaBosch")],
    }

  @property
  def engaged(self):
    return self.started and (self.sm["selfdriveState"].enabled or self.sm["selfdriveStateSP"].mads.enabled)

  def received_since_started(self, s):
    return s not in self.missing


class TestSpeedMode(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.ui, self.now = FakeUI(), 100.0
    self._keep = (sm_mod.ui_state, sm_mod.rl)
    rl = self._keep[1]
    sm_mod.ui_state = self.ui
    sm_mod.rl = NS(get_time=lambda: self.now, Rectangle=rl.Rectangle)
    self._icon, sm_mod.LongIndicator = sm_mod.LongIndicator, lambda: None
    self.m = SpeedMode()

  def tearDown(self):
    sm_mod.ui_state, sm_mod.rl = self._keep
    sm_mod.LongIndicator = self._icon
    super().tearDown()

  def test_switches_while_moving_with_nothing_engaged(self):
    assert self.m.switch(True)
    # the setting has to be on disk before the restart that reads it
    assert self.ui.params.writes == [("AlphaLongitudinalEnabled", True, True), ("OnroadCycleRequested", True, True)]

  def test_and_back(self):
    self.ui.CP.openpilotLongitudinalControl = self.ui.sm["carParams"].openpilotLongitudinalControl = True
    assert self.m.switch(False)
    assert self.ui.params.writes[0] == ("AlphaLongitudinalEnabled", False, True)

  @parameterized.expand([
    ("cruise", lambda u: setattr(u.sm["selfdriveState"], "enabled", True)),
    ("steering only", lambda u: setattr(u.sm["selfdriveStateSP"].mads, "enabled", True)),
    ("Honda's cruise without openpilot", lambda u: setattr(u.sm["carState"].cruiseState, "enabled", True)),
    ("Honda braking for something", lambda u: setattr(u.sm["carState"], "stockAeb", True)),
    ("Honda warning of something", lambda u: setattr(u.sm["carState"], "stockFcw", True)),
    ("car not heard", lambda u: setattr(u.sm["carState"], "canValid", False)),
    ("too hot to start again", lambda u: setattr(u.sm["deviceState"], "thermalStatus", ThermalStatus.overheated)),
    ("offroad", lambda u: setattr(u, "started", False)),
    ("no car state yet", lambda u: u.missing.add("carState")),
    ("no openpilot state yet", lambda u: u.missing.add("selfdriveState")),
    ("no steering state yet", lambda u: u.missing.add("selfdriveStateSP")),
    ("another brand", lambda u: setattr(u.CP, "brand", "toyota")),
    ("not offered on this car", lambda u: setattr(u.CP, "alphaLongitudinalAvailable", False)),
    ("car not known", lambda u: setattr(u, "CP", None)),
  ])
  def test_refuses(self, _, change):
    assert self.m.can_switch
    change(self.ui)
    assert not self.m.can_switch
    assert not self.m.switch(True)
    assert self.ui.params.writes == []

  def test_already_there(self):
    assert not self.m.switch(False)
    assert self.ui.params.writes == []

  def test_one_restart_at_a_time(self):
    assert self.m.switch(True)
    assert not self.m.switch(True) and not self.m.switch(False)
    assert len(self.ui.params.writes) == 2

  def test_shows_what_is_running_not_what_is_set(self):
    self.m.switch(True)
    assert not self.m.openpilot_speed
    self.ui.sm["carParams"].openpilotLongitudinalControl = True
    assert self.m.openpilot_speed

  def _at(self, t):
    self.now = 100.0 + t
    self.m.update()
    return self.m.switching

  def test_screen_stays_up_through_the_logged_restart(self):
    """The order and times of the 22e -> 22f restart."""
    self.m.switch(True)
    assert self._at(0.1)                    # the old session is still running, and would pass for a new one
    self.ui.started = False
    assert self._at(1.0)
    self.ui.started = True
    self.ui.missing = {"carParams", "carState", "selfdriveState", "selfdriveStateSP", "pandaStates"}
    assert self._at(2.6)
    self.ui.missing.remove("pandaStates")
    self.ui.sm["pandaStates"] = [NS(safetyModel="elm327")]
    assert self._at(5.5)
    self.ui.missing = set()
    self.ui.sm["carParams"].openpilotLongitudinalControl = True
    assert self._at(8.0)                    # talking to the car, but not in charge of it yet
    self.ui.sm["pandaStates"] = [NS(safetyModel="hondaBosch")]
    assert not self._at(9.5)

  def test_the_old_session_is_not_mistaken_for_the_new_one(self):
    self.m.switch(True)
    assert self._at(MIN_T + 1.0)            # still the old mode, so not done, however long it takes to go

  def test_gives_the_screen_back_if_openpilot_does_not_return(self):
    self.m.switch(True)
    self.ui.started = False
    assert self._at(GIVE_UP_T - 1)
    assert not self._at(GIVE_UP_T + 1)

  def _tap(self, x=300, y=90):
    return self.m.handle_tap(NS(x=x, y=y))

  def _run(self, t):
    """Frames, as the screen draws them, up to t seconds from now."""
    end = self.now + t
    while self.now < end:
      self.now += 0.05
      self.m.update()

  def test_waits_before_going_to_openpilot(self):
    self.m._press()
    self._run(COUNTDOWN_T - 0.3)
    assert self.m.counting_down and self.ui.params.writes == []
    self._run(0.5)
    assert self.m.switching and not self.m.counting_down
    assert self.ui.params.writes == [("AlphaLongitudinalEnabled", True, True), ("OnroadCycleRequested", True, True)]

  def test_a_tap_anywhere_calls_it_off(self):
    self.m._press()
    self._run(1.0)
    assert self._tap(x=20, y=200)
    self._run(COUNTDOWN_T * 2)
    assert not self.m.switching and self.ui.params.writes == []

  @parameterized.expand([
    ("cruise", lambda u: setattr(u.sm["selfdriveState"], "enabled", True)),
    ("steering", lambda u: setattr(u.sm["selfdriveStateSP"].mads, "enabled", True)),
    ("Honda's cruise", lambda u: setattr(u.sm["carState"].cruiseState, "enabled", True)),
    ("Honda braking", lambda u: setattr(u.sm["carState"], "stockAeb", True)),
    ("car turned off", lambda u: setattr(u, "started", False)),
  ])
  def test_countdown_stops_for_good(self, _, change):
    self.m._press()
    self._run(1.0)
    change(self.ui)
    self._run(0.1)
    assert not self.m.counting_down
    self._keep_ui, self.ui = self.ui, FakeUI()
    sm_mod.ui_state = self.ui
    self._run(COUNTDOWN_T * 2)              # and does not pick up again once that is over
    assert not self.m.switching and self.ui.params.writes == [] and self._keep_ui.params.writes == []

  def test_countdown_nobody_saw_is_dropped(self):
    self.m._press()
    self._run(1.0)
    self.now += 30.0                        # another page was up, so nothing here ran
    self._run(COUNTDOWN_T * 2)
    assert not self.m.switching and self.ui.params.writes == []

  def _hold(self, t=0.4):
    self.ui.sm["carStateSP"].cancelHeld = True
    self._run(t)
    self.ui.sm["carStateSP"].cancelHeld = False
    self._run(0.1)

  def test_holding_cancel_switches(self):
    self._run(2.0)
    self._hold()
    assert self.m.counting_down
    self._run(COUNTDOWN_T)
    assert self.m.switching and self.ui.params.writes[0] == ("AlphaLongitudinalEnabled", True, True)

  def test_holding_cancel_goes_back_to_honda_at_once(self):
    self.ui.sm["carParams"].openpilotLongitudinalControl = True
    self._run(2.0)
    self._hold()
    assert self.m.switching and self.ui.params.writes[0] == ("AlphaLongitudinalEnabled", False, True)

  def test_one_long_hold_counts_once(self):
    self._run(2.0)
    self._hold(COUNTDOWN_T + 5.0)
    assert self.m.switching and len(self.ui.params.writes) == 2

  def test_holding_again_calls_it_off(self):
    self._run(2.0)
    self._hold()
    self._run(0.5)
    self._hold()
    self._run(COUNTDOWN_T * 2)
    assert not self.m.switching and self.ui.params.writes == []

  @parameterized.expand([("openpilot", False), ("steering only", True)])
  def test_the_cancel_that_turns_it_off_does_not_switch(self, _, steering):
    on = self.ui.sm["selfdriveStateSP"].mads if steering else self.ui.sm["selfdriveState"]
    on.enabled = True
    self._run(5.0)
    on.enabled = False                      # CANCEL goes down, everything is off, and the finger stays on it
    self._run(0.5)
    self._hold(COUNTDOWN_T + 5.0)
    assert not self.m.switching and not self.m.counting_down and self.ui.params.writes == []

  @parameterized.expand([("steering on", "mads"), ("Honda's cruise on", "cruise")])
  def test_hold_does_nothing_with_something_on(self, _, what):
    (self.ui.sm["selfdriveStateSP"].mads if what == "mads" else self.ui.sm["carState"].cruiseState).enabled = True
    self._run(5.0)
    self._hold()
    self._run(COUNTDOWN_T * 2)
    assert not self.m.switching and self.ui.params.writes == []

  def test_hold_on_another_page_does_nothing(self):
    self._run(2.0)
    self.ui.sm["carStateSP"].cancelHeld = True
    self.now += 30.0                        # nothing here ran, then the page comes back with the button still down
    self._run(COUNTDOWN_T * 2)
    assert not self.m.switching and self.ui.params.writes == []

  def test_taps_during_the_restart_do_nothing(self):
    self.m.switch(True)
    assert self._tap() and self._tap(x=20, y=200)
    assert self.m.switching and len(self.ui.params.writes) == 2

  @parameterized.expand([("Honda", False), ("openpilot", True)])
  def test_a_tap_never_starts_it(self, _, op):
    self.ui.sm["carParams"].openpilotLongitudinalControl = op
    self._run(2.0)
    assert not self._tap() and not self._tap(x=20, y=200)      # goes home, as it always did
    self._run(COUNTDOWN_T * 2)
    assert not self.m.counting_down and not self.m.switching and self.ui.params.writes == []
