"""
Civic Si fork: let the driving model pick the speed while Honda's ACC keeps the gas, the brakes and its own AEB.

openpilot longitudinal would replace the camera's ACC message, which also carries Honda's AEB. Instead this turns the
model's speed plan into a set speed, and ICBM presses the cruise buttons to match it. The driver's set speed stays the
maximum. Honda's ACC can't be told to stop, so a planned stop (or braking it isn't giving) raises an alert instead.
"""
import numpy as np

from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants

LOOKAHEAD = 4.0  # s, covers the button presses and Honda's ACC reacting
MIN_SET_SPEED = 20 * CV.MPH_TO_MS  # same floor as ICBM

# The set speed moves once the plan has disagreed with it by enough for long enough (mph off x seconds). A small steady
# disagreement still gets through, so it climbs back to the driver's set speed, but the dash ignores wiggles in the plan.
DEADBAND = 1.0 * CV.MPH_TO_MS
DOWN_AREA = 4.0 * CV.MPH_TO_MS
UP_AREA = 8.0 * CV.MPH_TO_MS
ENTER_BELOW = 3.0 * CV.MPH_TO_MS  # the first move has to be at least this far under the current speed

# The model is often content with whatever speed the car is doing. Without this a slowdown would stick, so while the model
# isn't asking for less, work back up to the driver's set speed.
RELEASE_TIME = 4.0  # s per step
RELEASE_STEP = 1.0 * CV.MPH_TO_MS

STOP_HORIZON = 10.0  # s, the end of the plan
STOP_SPEED = 5.0 * CV.MPH_TO_MS
HARD_BRAKE = -1.8  # m/s^2 the model wants
HARD_BRAKE_MISSING = 1.0  # m/s^2 the car isn't giving
ALERT_TIME = 0.5  # s a brake request has to last
ALERT_MIN_SPEED = 5.0 * CV.MPH_TO_MS


class ModelSetSpeed:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.plan_filter = FirstOrderFilter(0.0, 0.5, dt, initialized=False)
    self.reset()

  def reset(self) -> None:
    self.plan_filter.initialized = False
    self.area = 0.0
    self.release_timer = 0.0
    self.v_max_prev: float | None = None
    self.target: float | None = None  # in dash speed, None while the driver's set speed applies
    self.brake_needed = False
    self.brake_timer = 0.0

  def update(self, model, a_target: float, v_ego: float, v_ego_cluster: float, a_ego: float, v_max: float,
             has_lead: bool, active: bool, override: bool = False) -> float | None:
    speeds = model.velocity.x
    if not active or len(speeds) != len(ModelConstants.T_IDXS):
      self.reset()
      return None

    # driver pressed + : they want more speed, so start over from the new maximum
    if self.v_max_prev is not None and v_max > self.v_max_prev + 0.1:
      self._move(None)
      self.plan_filter.initialized = False
    self.v_max_prev = v_max

    # driver on the gas: keep the last target, so letting go doesn't send the set speed back up to the maximum first
    if override:
      self.plan_filter.initialized = False
      self.area = 0.0
      self.release_timer = 0.0
      self.brake_needed = False
      self.brake_timer = 0.0
      return self.target

    # a_target is the model's own acceleration plus what openpilot adds on top (curves, acceleration personality)
    extra = (a_target - model.action.desiredAcceleration) * LOOKAHEAD
    # only the planned change counts: the model's idea of the current speed can be off by several mph
    plan = v_ego + self._planned_change(speeds, LOOKAHEAD) + extra

    # the dash reads higher than the true speed, and the set speed is in dash speed
    to_dash = float(np.clip(v_ego_cluster / v_ego, 0.95, 1.1)) if v_ego > MIN_SET_SPEED / 2 and v_ego_cluster > 0 else 1.0
    plan = self.plan_filter.update(plan) * to_dash

    if self.target is None:
      if plan < min(v_ego * to_dash, v_max) - ENTER_BELOW:
        self._move(plan)
    else:
      error = plan - self.target
      if abs(error) < DEADBAND or error * self.area < 0:
        self.area = 0.0
      else:
        self.area += error * self.dt
      if self.area < -DOWN_AREA or self.area > UP_AREA:
        self._move(plan)
      else:
        self.release_timer = self.release_timer + self.dt if error > -DEADBAND else 0.0
        if self.release_timer >= RELEASE_TIME:
          self._move(self.target + RELEASE_STEP)

    if self.target is not None:
      self.target = max(self.target, MIN_SET_SPEED)
      if self.target >= v_max:
        self.target = None

    self._update_brake_needed(speeds, a_target, v_ego, a_ego, has_lead)
    return self.target

  def _move(self, target: float | None) -> None:
    self.target = target
    self.area = 0.0
    self.release_timer = 0.0

  @staticmethod
  def _planned_change(speeds, t: float) -> float:
    return float(np.interp(t, ModelConstants.T_IDXS, speeds)) - speeds[0]

  def _update_brake_needed(self, speeds, a_target: float, v_ego: float, a_ego: float, has_lead: bool) -> None:
    # Honda's ACC brakes for a lead by itself, but it doesn't know about lights, signs or sharp turns
    wants_stop = not has_lead and v_ego + self._planned_change(speeds, STOP_HORIZON) < STOP_SPEED
    wants_more = a_target < HARD_BRAKE and a_ego > a_target + HARD_BRAKE_MISSING
    self.brake_timer = self.brake_timer + self.dt if v_ego > ALERT_MIN_SPEED and (wants_stop or wants_more) else 0.0
    self.brake_needed = self.brake_timer >= ALERT_TIME
