"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import log, custom
from opendbc.car import structs

from opendbc.car.chrysler.values import RAM_DT
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
GearShifter = structs.CarState.GearShifter
ButtonType = structs.CarState.ButtonEvent.Type

DRIVER_INPUT_FRAMES = 100  # 1 s, a pedal or button this recent explains cruise turning off


class CarSpecificEventsSP:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    self.CP = CP
    self.CP_SP = CP_SP

    self.low_speed_alert = False

    self.cruise_enabled_prev = False
    self.driver_input_timer = 0

  def update_cruise_dropped(self, CS: structs.CarState) -> bool:
    """Honda's ACC turned itself off. On the Civic Si it does this below ~25 mph, often while still braking for a lead."""
    if CS.gasPressed or CS.brakePressed or any(b.type in (ButtonType.cancel, ButtonType.mainCruise) for b in CS.buttonEvents):
      self.driver_input_timer = DRIVER_INPUT_FRAMES
    else:
      self.driver_input_timer = max(0, self.driver_input_timer - 1)

    dropped = self.cruise_enabled_prev and not CS.cruiseState.enabled and self.driver_input_timer == 0
    self.cruise_enabled_prev = CS.cruiseState.enabled
    return dropped

  def update(self, CS: structs.CarState, events: Events):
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
      if self.CP.pcmCruise and not self.CP.openpilotLongitudinalControl and self.update_cruise_dropped(CS):
        events_sp.add(EventNameSP.stockCruiseDropped)

    elif self.CP.brand == 'toyota':
      if self.CP.openpilotLongitudinalControl:
        if CS.cruiseState.standstill and not CS.brakePressed and self.CP_SP.enableGasInterceptor:
          if events.has(EventName.resumeRequired):
            events.remove(EventName.resumeRequired)

    return events_sp
