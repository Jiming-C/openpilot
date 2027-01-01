"""
Civic Si fork: when openpilot runs the speed, slow down for a curve the steering can't hold at the current speed.

Honda caps the steering torque in the power steering computer, so a tighter curve only fits at a lower speed. STEERING_STRENGTH is the
sideways acceleration measured on this car at full torque with hands off and the road's tilt removed. Upstream's curve_speed.py only
acts at 2.8 m/s^2, more than this steering ever reaches below 65 mph.
"""
import numpy as np

from opendbc.car import structs
from opendbc.car.honda.values import CAR
from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY, CV

STEERING_STRENGTH = {  # mph, m/s^2
  CAR.HONDA_CIVIC_2022: ([22.5, 27.5, 32.5, 37.5, 42.5, 47.5, 52.5], [0.73, 1.05, 1.10, 1.23, 1.45, 1.45, 1.65]),
}
MARGIN = 0.9  # of the steering's strength, the rest is for bumps and corrections
MIN_SPEED = 20 * CV.MPH_TO_MS
MAX_SPEED = 50 * CV.MPH_TO_MS  # a curve doesn't start a slowdown above this: too far under highway traffic
MAX_SLOWDOWN = 10 * CV.MPH_TO_MS
CURVE_ACCEL_MIN = -1.0  # m/s^2, cruise's own -0.5 gets there too late
LOOKAHEAD = 4.0  # s, farther out the model sees curves as gentler than they are and the needless slowdowns go up
START_MARGIN = 0.9  # m/s too fast before it acts
CLEAR_MARGIN = 0.3  # m/s
CONFIRM_TIME = 0.25  # s in a row, for starting
CLEAR_TIME = 0.5  # s in a row, for letting go
SAME_CURVES_TIME = 5.0  # s, curves closer together than this share one MAX_SLOWDOWN
SPEED_STEP = 0.25  # m/s


class SteeringCurveSpeed:
  def __init__(self, CP: structs.CarParams, dt: float):
    self.strength = STEERING_STRENGTH.get(CP.carFingerprint) if CP.openpilotLongitudinalControl else None
    self.dt = dt
    self.v_target: float | None = None
    self.v_start = 0.0
    self.confirm_time = 0.0
    self.clear_time = 0.0
    self.idle_time = SAME_CURVES_TIME

  def reset(self) -> None:
    self.v_target = None
    self.confirm_time = 0.0
    self.clear_time = 0.0
    self.idle_time = SAME_CURVES_TIME

  def holdable_speed(self, model, roll: float, v_max: float) -> float:
    """Fastest speed up to v_max at which the steering holds all of the road the model sees"""
    t, v, yaw_rate = (np.array(x) for x in (model.position.t, model.velocity.x, model.orientationRate.z))
    if not len(t) == len(v) == len(yaw_rate) or not len(t):
      return v_max
    ahead = t < LOOKAHEAD
    curvature = yaw_rate[ahead] / np.maximum(v[ahead], 3.0)

    speeds = np.arange(v_max, MIN_SPEED, -SPEED_STEP)
    strength = MARGIN * np.interp(speeds * CV.MS_TO_MPH, *self.strength)
    needed = np.max(np.abs(speeds[:, None] ** 2 * curvature - ACCELERATION_DUE_TO_GRAVITY * roll), axis=1)
    holds = np.flatnonzero(needed <= strength)
    return float(speeds[holds[0]]) if len(holds) else min(MIN_SPEED, v_max)

  def update(self, model, roll: float, v_ego: float, steering: bool) -> float | None:
    """Speed to slow to, None when the curve is no reason to"""
    if self.strength is None:
      return None
    if not steering:
      self.reset()
      return None

    if self.v_target is None:
      self.idle_time += self.dt
      too_fast = MIN_SPEED < v_ego < MAX_SPEED and self.holdable_speed(model, roll, v_ego) < v_ego - START_MARGIN
      self.confirm_time = self.confirm_time + self.dt if too_fast else 0.0
      if self.confirm_time < CONFIRM_TIME - 1e-6:
        return None
      if self.idle_time >= SAME_CURVES_TIME:
        self.v_start = v_ego
      self.clear_time = 0.0

    holdable = self.holdable_speed(model, roll, self.v_start)
    self.clear_time = self.clear_time + self.dt if holdable >= self.v_start - CLEAR_MARGIN else 0.0
    if self.clear_time >= CLEAR_TIME - 1e-6:
      self.reset()
      self.idle_time = 0.0
      return None
    self.v_target = max(holdable, self.v_start - MAX_SLOWDOWN)
    return self.v_target
