from types import SimpleNamespace as NS

from opendbc.car.honda.values import CAR
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.sharp_curve_helper import SharpCurveHelper
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

SHARP = custom.OnroadEventSP.EventName.sharpCurveAhead


def drive(helper, lat_accel, mph=60, start=2.0, plan_slows=1.0, frames=40, **cs):
  """how often it warns with a curve of lat_accel (at today's speed) starting `start` seconds ahead"""
  v = mph * CV.MPH_TO_MS
  curvature = [lat_accel / v ** 2 if t >= start else 0.0 for t in ModelConstants.T_IDXS]
  plan = [v * plan_slows] * len(curvature)
  state = {"vEgo": v, "steeringPressed": False, "leftBlinker": False, "rightBlinker": False, "latActive": True} | cs
  sm = {"carState": NS(**state), "carControl": NS(latActive=state["latActive"]),
        "modelV2": NS(orientationRate=NS(z=[k * p for k, p in zip(curvature, plan, strict=True)]), velocity=NS(x=plan))}
  count = 0
  for _ in range(frames):
    events = EventsSP()
    helper.update(sm, events)
    count += events.has(SHARP)
  return count


class TestSharpCurveHelper(OpenpilotTestCase):
  def setUp(self):
    self.helper = SharpCurveHelper(NS(carFingerprint=CAR.HONDA_CIVIC_2022))

  def test_warns_once_per_curve(self):
    self.assertEqual(drive(self.helper, 3.0), 1)
    self.assertEqual(drive(self.helper, 0.0, frames=20), 0)
    self.assertEqual(drive(self.helper, 3.0), 0)  # a flicker in the same curve
    self.assertEqual(drive(self.helper, 0.0, frames=80), 0)
    self.assertEqual(drive(self.helper, -3.0), 1)

  def test_a_plan_that_slows_down_doesnt_hide_it(self):
    self.assertEqual(drive(self.helper, 3.0, plan_slows=0.7), 1)

  @parameterized.expand([
    ("holdable", {"lat_accel": 2.3}),
    ("too far to be sure", {"lat_accel": 3.0, "start": 5.0}),
    ("slow", {"lat_accel": 3.0, "mph": 25}),
    ("not steering", {"lat_accel": 3.0, "latActive": False}),
    ("driver steering", {"lat_accel": 3.0, "steeringPressed": True}),
    ("turning on purpose", {"lat_accel": 3.0, "leftBlinker": True}),
    ("one bad frame", {"lat_accel": 3.0, "frames": 3}),
  ])
  def test_stays_quiet(self, _, kwargs):
    self.assertEqual(drive(self.helper, **kwargs), 0)

  def test_only_on_the_car_it_was_measured_on(self):
    self.assertEqual(drive(SharpCurveHelper(NS(carFingerprint=CAR.HONDA_ACCORD)), 3.0), 0)
