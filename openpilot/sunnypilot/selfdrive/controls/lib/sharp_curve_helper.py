"""
Civic Si fork: say so before a curve the steering can't hold, instead of once it has already run out ("Turn Exceeds Steering Limit").

Measured on this car over 140 minutes of openpilot steering alone above 30 mph: it holds what it's asked for up to about
2.5 m/s^2 of lateral acceleration. Asked for 2.5 to 3, the torque is maxed 86% of the time and it gets 0.64 of the way.
Alert only, it changes nothing about the steering or the speed.
"""
import numpy as np

from openpilot.cereal import custom, messaging
from opendbc.car import structs
from opendbc.car.honda.values import CAR
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

STEERING_LIMIT = {CAR.HONDA_CIVIC_2022: 2.5}  # m/s^2
MIN_SPEED = 30 * CV.MPH_TO_MS
NEAR, FAR = 1.0, 4.0  # s ahead. Closer is too late to help, farther the model's guess gets loose
CONFIRM_FRAMES = 4  # 0.2 s in a row
REARM_FRAMES = int(3.0 / DT_MDL)  # one warning per curve


class SharpCurveHelper:
  def __init__(self, CP: structs.CarParams):
    self.limit = STEERING_LIMIT.get(CP.carFingerprint)
    self.sharp_frames = 0
    self.quiet_frames = REARM_FRAMES
    t = np.array(ModelConstants.T_IDXS)
    self.window = (t >= NEAR) & (t <= FAR)

  def predicted_lat_accel(self, model, v_ego: float) -> float:
    """Of the road ahead at today's speed: the model's own plan may already count on slowing down."""
    if len(model.orientationRate.z) != len(self.window) or len(model.velocity.x) != len(self.window):
      return 0.0
    curvature = np.array(model.orientationRate.z)[self.window] / np.maximum(np.array(model.velocity.x)[self.window], 2.0)
    return float(np.max(np.abs(curvature)) * v_ego ** 2)

  def update(self, sm: messaging.SubMaster, events_sp: EventsSP) -> None:
    if self.limit is None:
      return

    CS = sm['carState']
    # with the driver steering or signaling, they already know
    watching = sm['carControl'].latActive and CS.vEgo > MIN_SPEED and not (CS.steeringPressed or CS.leftBlinker or CS.rightBlinker)
    sharp = watching and self.predicted_lat_accel(sm['modelV2'], CS.vEgo) > self.limit
    self.sharp_frames = self.sharp_frames + 1 if sharp else 0

    if self.sharp_frames == CONFIRM_FRAMES and self.quiet_frames >= REARM_FRAMES:
      events_sp.add(custom.OnroadEventSP.EventName.sharpCurveAhead)
    self.quiet_frames = 0 if self.sharp_frames >= CONFIRM_FRAMES else self.quiet_frames + 1
