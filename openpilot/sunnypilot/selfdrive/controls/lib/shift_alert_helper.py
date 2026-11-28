"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import messaging, custom

from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

# Three marks through the amber band, then the redline tone. The first and last are deliberately
# the same numbers the rev bar changes color on (AMBER_RPM and RED_RPM in manual_gauge.py), so
# the sound and the color move together instead of drifting apart by a few hundred rpm.
BEEP_RPM = (4800.0, 5150.0, 5500.0)
HOLD_RPM = 5900.0

# Each mark re-arms only once the revs fall back a clear margin below it. Without the hysteresis
# a steady throttle sitting right on a threshold would chatter the beep on and off.
REARM_MARGIN = 250.0

# soundd only restarts a sound when selfdriveState.alertSound changes, and a shiftBeep alert holds
# that field for its duration (0.2 s, events.py). A second beep inside the window just extends the
# same alert, so soundd never sees a change and the beep is lost: through the real helper, alert
# manager and soundd, a pull in 1st (marks 0.15 s apart) played one beep of three. Beeps at least
# this far apart let soundd see the alert end between them. A mark crossed sooner waits; if the
# revs pass the next one meanwhile, the two share a beep, and past HOLD_RPM the held tone takes
# over anyway. In 2nd the marks are 0.35 s apart, so there nothing waits.
MIN_BEEP_GAP = 0.3              # s: the 0.2 s alert plus two of soundd's 20 Hz polls

# Only while driving the car yourself: engaged, the computer picks the moment to change speed
# and a shift cue is noise. Below this throttle you are not accelerating, so nothing is coming.
MIN_PEDAL = 0.15
MIN_GEAR, MAX_GEAR = 1, 5       # nothing to go up to out of 6th

# No param switch. This branch ships prebuilt, so the key map is compiled into params_pyx.so and a
# new key in params_keys.h never reaches the device: Params.get_bool raises UnknownKeyName, which
# took plannerd down at construction and with it engagement, the green-light chime and every shift
# sound (routes 000001b4-b6). The gates in update() already keep the cue silent on an automatic,
# while engaged, in 6th and off the throttle, so it needs no separate off switch to be safe.
ENABLED = True


class ShiftAlertHelper:
  def __init__(self):
    self.enabled = ENABLED
    # which marks have already fired on this climb
    self._armed = [True] * len(BEEP_RPM)
    self._holding = False
    self._was_active = False
    self._frame = 0
    self._last_beep = -10 ** 6      # frame of the last beep, at plannerd's DT_MDL

  def update(self, sm: messaging.SubMaster, events_sp: EventsSP) -> None:
    self._frame += 1
    cs_sp = sm['carStateSP']
    rpm = max(0.0, float(cs_sp.engineRpm))
    gear = int(cs_sp.gearMt)

    # the cue only makes sense while you are the one choosing the gear, on the power, with a
    # gear above you to go to
    active = (self.enabled and not sm['carControl'].enabled
              and MIN_GEAR <= gear <= MAX_GEAR and cs_sp.pedalGas > MIN_PEDAL)

    if not active:
      self._armed = [True] * len(BEEP_RPM)
      self._holding = False
      self._was_active = False
      return

    if not self._was_active:
      # arriving already above a mark is not a crossing. Squeezing the throttle at 5100 rpm
      # must not beep for a line passed long before, so those marks are spent silently.
      self._armed = [rpm < mark for mark in BEEP_RPM]
      self._holding = rpm >= HOLD_RPM
    self._was_active = True

    # re-arm on the way down, so one climb gives one beep per mark
    for i, mark in enumerate(BEEP_RPM):
      if rpm < mark - REARM_MARGIN:
        self._armed[i] = True

    if rpm >= HOLD_RPM:
      # past the red line the tone sustains: there is nothing left to count up to
      self._holding = True
      events_sp.add(custom.OnroadEventSP.EventName.shiftHold)
      return

    if self._holding and rpm < HOLD_RPM - REARM_MARGIN:
      self._holding = False
    if self._holding:
      # still over the line as far as the hysteresis is concerned
      events_sp.add(custom.OnroadEventSP.EventName.shiftHold)
      return

    # still inside the last beep's window: hold any new mark, armed, until soundd can play it
    if (self._frame - self._last_beep) * DT_MDL < MIN_BEEP_GAP:
      return

    # highest mark first: crossing two in one frame should beep once, not twice
    for i in range(len(BEEP_RPM) - 1, -1, -1):
      if rpm >= BEEP_RPM[i] and self._armed[i]:
        # everything below is now spent too, or dropping back through them would beep again
        for j in range(i + 1):
          self._armed[j] = False
        self._last_beep = self._frame
        events_sp.add(custom.OnroadEventSP.EventName.shiftBeep)
        return
