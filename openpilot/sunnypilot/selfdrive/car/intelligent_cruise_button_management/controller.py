"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.cereal import custom
from opendbc.car.structs import car
from opendbc.car import structs, apply_hysteresis
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.helpers import get_minimum_set_speed
from openpilot.sunnypilot.selfdrive.car.cruise_ext import CRUISE_BUTTON_TIMER, update_manual_button_timers

LongitudinalPlanSource = custom.LongitudinalPlanSP.LongitudinalPlanSource
State = custom.IntelligentCruiseButtonManagement.IntelligentCruiseButtonManagementState
SendButtonState = custom.IntelligentCruiseButtonManagement.SendButtonState

ALLOWED_SPEED_THRESHOLD = 1.8  # m/s, ~4 MPH
HYST_GAP = 0.0  # currently disabled; TODO-SP: might need to be brand-specific
INACTIVE_TIMER = 1.2  # s after engaging or a driver press, longer than the car takes to show the new set speed
V_CRUISE_UNSET = 255  # km/h

# A press is a short tap, then wait for the car to show it. Holding the button is a different command on some cars (Honda: 5 mph).
TAP_FRAMES = 15  # 0.15 s, a driver's tap is 0.1-0.2 s
TAP_GAP_FRAMES = 10  # the button has to come back up between taps
TAP_TIMEOUT_FRAMES = 60  # from the release, for the car to show the change
MAX_IGNORED_TAPS = 5  # then take a break
# Honda sometimes ignores our button messages for a few seconds and then takes them again (seen with cancel on two drives, cause
# unknown), so giving up for good would leave a slowdown stuck halfway.
RETRY_FRAMES = 500  # 5 s


SEND_BUTTONS = {
  State.increasing: SendButtonState.increase,
  State.decreasing: SendButtonState.decrease,
}


class IntelligentCruiseButtonManagement:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    self.CP = CP
    self.CP_SP = CP_SP

    self.v_target = 0
    self.v_target_prev = 0
    self.v_cruise_cluster = 0
    self.v_cruise_min = 0
    self.cruise_button = SendButtonState.none
    self.state = State.inactive
    self.pre_active_timer = 0

    self.settled_target: int | None = None  # target the car's steps can't hit exactly, already as close below it as they get

    self.is_ready = False
    self.is_ready_prev = False
    self.v_target_ms_last = 0.0
    self.is_metric = False

    self.cruise_button_timers = dict(CRUISE_BUTTON_TIMER)

    self.tap_button = SendButtonState.none
    self.tap_frame = 0
    self.tap_start_speed = 0
    self.ignored_taps = 0
    self.retry_timer = 0
    self.tap_step = 1  # how far the last tap that worked moved the set speed
    self.tap_measuring = False

  @property
  def v_cruise_equal(self) -> bool:
    return self.v_target == self.v_cruise_cluster

  def update_calculations(self, CS: car.CarState, LP_SP: custom.LongitudinalPlanSP) -> None:
    speed_conv = CV.MS_TO_KPH if self.is_metric else CV.MS_TO_MPH
    ms_conv = CV.KPH_TO_MS if self.is_metric else CV.MPH_TO_MS

    self.v_target_ms_last = apply_hysteresis(LP_SP.vTarget, self.v_target_ms_last, HYST_GAP * ms_conv)

    self.v_target_prev = self.v_target
    self.v_target = round(self.v_target_ms_last * speed_conv)
    self.v_cruise_min = get_minimum_set_speed(self.is_metric)
    self.v_cruise_cluster = round(CS.cruiseState.speedCluster * speed_conv)

    # never raise past the driver's own set speed, whatever the plan says
    self.v_target = min(self.v_target, max(round(CS.vCruise * CV.KPH_TO_MS * speed_conv), self.v_cruise_cluster))

  def update_state_machine(self) -> custom.IntelligentCruiseButtonManagement.SendButtonState:
    self.pre_active_timer = max(0, self.pre_active_timer - 1)

    # HOLDING, ACCELERATING, DECELERATING, PRE_ACTIVE
    if self.state != State.inactive:
      if not self.is_ready:
        self.settled_target = None
        self.state = State.inactive

      else:
        # PRE_ACTIVE
        if self.state == State.preActive:
          if self.pre_active_timer <= 0:
            if self.v_cruise_equal:
              self.state = State.holding

            elif self.v_target > self.v_cruise_cluster:
              self.state = State.increasing

            elif self.v_target < self.v_cruise_cluster and self.v_cruise_cluster > self.v_cruise_min:
              self.state = State.decreasing

        # HOLDING
        elif self.state == State.holding:
          # don't hunt around a target when the car moves its set speed in bigger steps
          if not self.v_cruise_equal and (self.v_target != self.settled_target or self.v_cruise_cluster > self.v_target):
            self.settled_target = None
            self.state = State.preActive

        # ACCELERATING
        elif self.state == State.increasing:
          if self.v_target <= self.v_cruise_cluster:
            self.state = State.holding

        # DECELERATING
        elif self.state == State.decreasing:
          if self.v_target >= self.v_cruise_cluster or self.v_cruise_cluster <= self.v_cruise_min:
            # only when the car's own step crossed the target, not when the target itself moved up
            if self.v_target == self.v_target_prev:
              self.settled_target = self.v_target
            self.state = State.holding

    # INACTIVE
    elif self.state == State.inactive:
      if self.is_ready and not self.is_ready_prev:
        self.pre_active_timer = int(INACTIVE_TIMER / DT_CTRL)
        self.state = State.preActive

    send_button = SEND_BUTTONS.get(self.state, SendButtonState.none)

    return send_button

  def update_readiness(self, CS: car.CarState, CC: car.CarControl) -> None:
    update_manual_button_timers(CS, self.cruise_button_timers)

    ready = CC.enabled and not CC.cruiseControl.override and not CC.cruiseControl.cancel and not CC.cruiseControl.resume
    button_pressed = any(self.cruise_button_timers[k] > 0 for k in self.cruise_button_timers)

    has_set_speed = CS.cruiseState.speedCluster > 0 and 0 < CS.vCruise < V_CRUISE_UNSET

    self.is_ready = ready and not button_pressed and has_set_speed

  def update_tap(self, wanted: custom.IntelligentCruiseButtonManagement.SendButtonState) -> custom.IntelligentCruiseButtonManagement.SendButtonState:
    if not self.is_ready:
      self.tap_button = SendButtonState.none
      self.ignored_taps = 0
      self.tap_measuring = False
      return SendButtonState.none

    # only our taps move the set speed while ready, a driver press ends that
    if self.tap_measuring and self.v_cruise_cluster != self.tap_start_speed:
      self.tap_step = abs(self.v_cruise_cluster - self.tap_start_speed)

    if self.tap_button != SendButtonState.none:
      self.tap_frame += 1
      if self.tap_frame < TAP_FRAMES:
        return self.tap_button
      released = self.tap_frame - TAP_FRAMES
      shown = self.v_cruise_cluster != self.tap_start_speed
      if released < TAP_GAP_FRAMES or not (shown or released >= TAP_TIMEOUT_FRAMES):
        return SendButtonState.none
      self.ignored_taps = 0 if shown else self.ignored_taps + 1
      self.tap_button = SendButtonState.none

    if self.ignored_taps >= MAX_IGNORED_TAPS:
      self.retry_timer += 1
      if self.retry_timer < RETRY_FRAMES:
        return SendButtonState.none
      self.ignored_taps = 0
    self.retry_timer = 0

    if wanted == SendButtonState.none:
      return SendButtonState.none

    # a tap that moves several mph must not land above the target. It has always gone down first, so the step is known
    if wanted == SendButtonState.increase and self.v_cruise_cluster + self.tap_step > self.v_target:
      return SendButtonState.none

    self.tap_button = wanted
    self.tap_frame = 0
    self.tap_start_speed = self.v_cruise_cluster
    self.tap_measuring = True
    return self.tap_button

  def run(self, CS: car.CarState, CC: car.CarControl, LP_SP: custom.LongitudinalPlanSP, is_metric: bool) -> None:
    if self.CP_SP.pcmCruiseSpeed:
      return

    self.is_metric = is_metric

    self.update_calculations(CS, LP_SP)
    self.update_readiness(CS, CC)

    self.cruise_button = self.update_tap(self.update_state_machine())

    self.is_ready_prev = self.is_ready
