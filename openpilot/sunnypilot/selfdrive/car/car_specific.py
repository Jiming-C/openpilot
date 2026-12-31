"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from collections import deque
from statistics import median

from openpilot.cereal import log, custom
from opendbc.car import structs
from opendbc.car.common.conversions import Conversions as CV

from opendbc.car.chrysler.values import RAM_DT
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
GearShifter = structs.CarState.GearShifter
ButtonType = structs.CarState.ButtonEvent.Type

DRIVER_INPUT_FRAMES = 100  # 1 s, a pedal or button this recent explains cruise turning off
SET_RESPONSE_FRAMES = 40  # 0.4 s, Honda's cruise is on within 0.17 s of letting go of SET or RES, or not at all
HANDS_ON_FRAMES = 300  # 3 s, SET can still be refused for a moment after the camera stops asking for hands
CANCEL_IGNORED_FRAMES = 100  # 1 s, Honda usually takes our cancel in 0.1 to 0.6 s. Once it took 41 s.
LOW_SPEED_WARN_SPEED = 34 * CV.MPH_TO_MS  # with the braking below: 2 to 3 s of notice before Honda's low speed cutoff
LOW_SPEED_WARN_ACCEL = -1.0  # m/s^2
STOCK_MIN_SET_SPEED = 26 * CV.MPH_TO_MS

# The steering rack drops our torque on some bumps. It only matters in a curve with nobody holding the wheel: 5 times in 11 h of
# logs, and the wheel went 3 to 13 deg straighter each time. Going straight the wheel barely moves,
# and a driver holding on feels it.
SLIP_MIN_SPEED = 25 * CV.MPH_TO_MS
SLIP_MIN_ANGLE = 4.0  # deg
SLIP_MAX_DRIVER_TORQUE = 500
SLIP_HISTORY_FRAMES = 30  # 0.3 s, up to the bump
SLIP_BUMP_FRAMES = 5  # the bump itself shakes the wheel and the torque sensor
SLIP_REARM_FRAMES = 300  # 3 s


class CarSpecificEventsSP:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    self.CP = CP
    self.CP_SP = CP_SP

    self.low_speed_alert = False

    self.cruise_enabled_prev = False
    self.driver_input_timer = 0
    self.set_timer = 0
    self.hands_on_timer = 0
    self.cancel_timer = 0

    self.steer_cut_out_prev = False
    self.steer_history: deque[tuple[float, float]] = deque(maxlen=SLIP_HISTORY_FRAMES)
    self.slip_timer = 0

  def update_cruise_dropped(self, CS: structs.CarState, cancel: bool = False) -> bool:
    """Honda's ACC turned itself off. On the Civic Si it does this below ~25 mph, often while still braking for a lead."""
    # cancel: we turned it off ourselves. Honda can take almost 3 s to listen while the gas is held.
    if cancel or CS.gasPressed or CS.brakePressed or any(b.type in (ButtonType.cancel, ButtonType.mainCruise) for b in CS.buttonEvents):
      self.driver_input_timer = DRIVER_INPUT_FRAMES
    else:
      self.driver_input_timer = max(0, self.driver_input_timer - 1)

    dropped = self.cruise_enabled_prev and not CS.cruiseState.enabled and self.driver_input_timer == 0
    self.cruise_enabled_prev = CS.cruiseState.enabled
    return dropped

  def update_set_refused(self, CS: structs.CarState, hands_on_level: int) -> int | None:
    """SET or RES did nothing. Honda says so on a part of the dash that's easy to miss, and never says why."""
    self.hands_on_timer = HANDS_ON_FRAMES if hands_on_level > 0 else max(0, self.hands_on_timer - 1)

    if CS.cruiseState.enabled or not CS.cruiseState.available or CS.brakePressed:
      self.set_timer = 0
    elif any(b.type in (ButtonType.accelCruise, ButtonType.decelCruise) and not b.pressed for b in CS.buttonEvents):
      self.set_timer = SET_RESPONSE_FRAMES
    elif self.set_timer > 0:
      self.set_timer -= 1
      if self.set_timer == 0:
        if CS.vEgo < STOCK_MIN_SET_SPEED:
          return EventNameSP.stockCruiseRefusedSpeed
        if self.hands_on_timer > 0:
          return EventNameSP.stockCruiseRefusedHandsOn
    return None

  def update_steering_slipped(self, CS: structs.CarState, cut_out: bool, lat_active: bool) -> bool:
    """A bump made the rack let go in a curve. "Turn Exceeds Steering Limit" only notices about a second later."""
    self.slip_timer = max(0, self.slip_timer - 1)
    before_bump = list(self.steer_history)[:-SLIP_BUMP_FRAMES]
    self.steer_history.append((CS.steeringAngleDeg, abs(CS.steeringTorque)))

    started = cut_out and not self.steer_cut_out_prev
    self.steer_cut_out_prev = cut_out
    if not started or not lat_active or CS.vEgo < SLIP_MIN_SPEED or self.slip_timer > 0 or not before_bump:
      return False

    angles, torques = zip(*before_bump, strict=True)
    slipped = abs(median(angles)) >= SLIP_MIN_ANGLE and median(torques) < SLIP_MAX_DRIVER_TORQUE
    if slipped:
      self.slip_timer = SLIP_REARM_FRAMES
    return slipped

  def update(self, CS: structs.CarState, events: Events, hands_on_level: int = 0, cancel: bool = False,
             steer_cut_out: bool = False, lat_active: bool = False):
    events_sp = EventsSP()

    if self.CP.brand == 'chrysler':
      if self.CP.carFingerprint in RAM_DT:
        # remove belowSteerSpeed event from CarSpecificEvents as RAM_DT uses a different logic
        if events.has(EventName.belowSteerSpeed):
          events.remove(EventName.belowSteerSpeed)

        # TODO-SP: use if/elif to have the gear shifter condition takes precedence over the speed condition
        # TODO-SP: add 1 m/s hysteresis
        if CS.vEgo >= self.CP.minEnableSpeed:
          self.low_speed_alert = False
        if self.CP.minEnableSpeed >= 14.5 and CS.gearShifter != GearShifter.drive:
          self.low_speed_alert = True
      if self.low_speed_alert:
        events.add(EventName.belowSteerSpeed)

    elif self.CP.brand == 'honda':
      if self.update_steering_slipped(CS, steer_cut_out, lat_active):
        events_sp.add(EventNameSP.steeringSlipped)
      if self.CP.pcmCruise and not self.CP.openpilotLongitudinalControl:
        if self.update_cruise_dropped(CS, cancel):
          events_sp.add(EventNameSP.stockCruiseDropped)
        if CS.cruiseState.enabled and CS.vEgo < LOW_SPEED_WARN_SPEED and CS.aEgo < LOW_SPEED_WARN_ACCEL and not CS.brakePressed:
          events_sp.add(EventNameSP.stockCruiseLowSpeed)
        self.cancel_timer = self.cancel_timer + 1 if cancel and CS.cruiseState.enabled else 0
        if self.cancel_timer > CANCEL_IGNORED_FRAMES:
          events_sp.add(EventNameSP.stockCruiseStillOn)
        if (refused := self.update_set_refused(CS, hands_on_level)) is not None:
          events_sp.add(refused)
        # with cruise off the camera only gives up its own steering, which we've already replaced
        if CS.cruiseState.enabled and hands_on_level > 0:
          events_sp.add(EventNameSP.stockHandsOn if hands_on_level == 1 else EventNameSP.stockHandsOnFinal)

    elif self.CP.brand == 'toyota':
      if self.CP.openpilotLongitudinalControl:
        if CS.cruiseState.standstill and not CS.brakePressed and self.CP_SP.enableGasInterceptor:
          if events.has(EventName.resumeRequired):
            events.remove(EventName.resumeRequired)

    return events_sp
