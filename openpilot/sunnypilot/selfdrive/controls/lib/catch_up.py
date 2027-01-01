"""
Civic Si fork: RES while openpilot runs the speed means "go up to my set speed".

On an open road the driving model often holds a speed well under the set speed. After a RES tap this adds gentle gas until the set
speed, and gives up for a car, a curve or a model that wants to slow down. It only ever raises the model's own request: the plan for
cars ahead, the set speed and the curve slowdown still have the last word.
"""
import numpy as np

from opendbc.car import structs
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.steering_curve_speed import STEERING_STRENGTH

ButtonType = structs.CarState.ButtonEvent.Type
RES = (ButtonType.accelCruise, ButtonType.resumeCruise)
SET = (ButtonType.decelCruise, ButtonType.setCruise)

ACCEL = 0.6  # m/s^2, 1.3 mph per second
JERK = 0.5  # m/s^3, easing in
JERK_OUT = 2.0  # m/s^3, easing out when nothing is in the way
MIN_SPEED = 25 * CV.MPH_TO_MS
MIN_RPM = 1500  # no extra gas in too high a gear
START_GAP = 4 * CV.MPH_TO_MS  # under the set speed
DONE_GAP = 0.5  # m/s
TAP_TIME = 3.0  # s a tap waits for openpilot to engage and the road to be clear
MAX_TIME = 20.0  # s, then it takes another tap

LEAD_DISTANCE = 100.0  # m
LEAD_TIME = 12.0  # s until it would reach a slower car
CURVE_TIME = 8.0  # s ahead
CURVE_MARGIN = 0.5  # of the steering's strength, at the speeds it would take the curve
MODEL_SLOWS = -0.15  # m/s^2. On a clear road the model stays above this 97% of the time, even when driven faster than it would
MODEL_BRAKES = -0.3  # m/s^2, no waiting
PLAN_SLOWS = -0.5  # m/s, the model's average speed over its plan against now
PLAN_END_SLOWS = -1.0  # m/s, the speed at the end of it
CONFIRM_TIME = 0.25  # s in a row, for the road to count as clear or not


class CatchUp:
  def __init__(self, CP: structs.CarParams, dt: float = DT_MDL):
    self.strength = STEERING_STRENGTH.get(CP.carFingerprint)
    self.enabled = CP.openpilotLongitudinalControl and self.strength is not None
    self.dt = dt
    self.active = False
    self.accel = 0.0
    self.tap_time = 0.0
    self.active_time = 0.0
    self.clear_time = 0.0
    self.blocked_time = 0.0
    self.release_toggle: int | None = None

  def _released(self, release_toggle: int) -> int:
    released = 0 if self.release_toggle is None else self.release_toggle ^ release_toggle
    self.release_toggle = release_toggle
    return released

  @staticmethod
  def _lead_in_the_way(radar_state) -> bool:
    return any(lead.present and (lead.dRel < LEAD_DISTANCE or lead.dRel < -lead.vRel * LEAD_TIME)
               for lead in (radar_state.leadOne, radar_state.leadTwo))

  def _curve_ahead(self, model, v_ego: float, v_cruise: float) -> bool:
    t, v, yaw_rate = (np.array(x) for x in (model.velocity.t, model.velocity.x, model.orientationRate.z))
    if not len(t) == len(v) == len(yaw_rate) == ModelConstants.IDX_N:
      return True
    ahead = t < CURVE_TIME
    speeds = np.minimum(v_ego + ACCEL * t[ahead], max(v_cruise, v_ego))
    lat_accel = np.abs(yaw_rate[ahead]) / np.maximum(v[ahead], 3.0) * speeds ** 2
    return bool(np.any(lat_accel > CURVE_MARGIN * np.interp(speeds * CV.MS_TO_MPH, *self.strength)))

  @staticmethod
  def _model_slows(model, v_ego: float) -> bool:
    t, v = np.array(model.velocity.t), np.array(model.velocity.x)
    if not len(t) == len(v) == ModelConstants.IDX_N:
      return True
    plan_speed = np.sum((v[1:] + v[:-1]) / 2 * np.diff(t)) / (t[-1] - t[0])
    return bool(model.action.desiredAcceleration < MODEL_SLOWS or plan_speed < v_ego + PLAN_SLOWS or v[-1] < v_ego + PLAN_END_SLOWS)

  def update(self, sm, v_cruise: float, a_model: float) -> float:
    """The model's acceleration, or more while catching up"""
    if not self.enabled:
      return a_model

    CS, CC, model = sm['carState'], sm['carControl'], sm['modelV2']
    released = self._released(sm['selfdriveStateSP'].buttonsReleaseToggle)
    self.tap_time = TAP_TIME if any(released >> b & 1 for b in RES) else max(0.0, self.tap_time - self.dt)

    slower = CS.brakePressed or any(released >> b & 1 for b in SET)
    if slower:
      self.tap_time = 0.0

    stop = (not CC.longActive or CC.cruiseControl.override or CS.gasPressed or slower or CS.vEgo < MIN_SPEED
            or CS.leftBlinker or CS.rightBlinker or model.action.shouldStop or model.action.desiredAcceleration < MODEL_BRAKES)
    blocked = (stop or sm['carStateSP'].engineRpm < MIN_RPM or self._model_slows(model, CS.vEgo) or self._lead_in_the_way(sm['radarState'])
               or self._curve_ahead(model, CS.vEgo, v_cruise))
    self.clear_time = 0.0 if blocked else self.clear_time + self.dt
    self.blocked_time = self.blocked_time + self.dt if blocked else 0.0
    give_up = stop or self.blocked_time >= CONFIRM_TIME - 1e-6

    self.active_time += self.dt
    if self.tap_time > 0.0 and self.clear_time >= CONFIRM_TIME - 1e-6 and CS.vEgo < v_cruise - START_GAP:
      self.active = True
      self.active_time = 0.0
      self.tap_time = 0.0
    elif give_up or CS.vEgo > v_cruise - DONE_GAP or self.active_time > MAX_TIME:
      self.active = False

    if self.active:
      self.accel = min(max(self.accel, a_model, 0.0) + JERK * self.dt, ACCEL)
    elif give_up:
      self.accel = 0.0
    else:
      self.accel = max(0.0, self.accel - JERK_OUT * self.dt)
    return max(a_model, self.accel) if self.accel > 0.0 else a_model
