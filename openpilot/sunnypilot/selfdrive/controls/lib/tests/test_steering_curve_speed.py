"""
Civic Si fork: slowing down for curves the steering can't hold.
"""
from types import SimpleNamespace

import numpy as np

from opendbc.car.honda.values import CAR
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
from openpilot.sunnypilot.selfdrive.controls.lib.steering_curve_speed import CURVE_ACCEL_MIN, SteeringCurveSpeed

MPH = CV.MPH_TO_MS
T = np.array(ModelConstants.T_IDXS)


def _cp(openpilot_longitudinal=True, car=CAR.HONDA_CIVIC_2022):
  return SimpleNamespace(carFingerprint=car, openpilotLongitudinalControl=openpilot_longitudinal)


def _model(v, radius=None, starts=0.0, n=len(T)):
  curvature = np.where(T >= starts, 1 / radius if radius else 0.0, 0.0)[:n]
  return SimpleNamespace(position=SimpleNamespace(t=list(T)), velocity=SimpleNamespace(x=[v] * n),
                         orientationRate=SimpleNamespace(z=list(v * curvature)))


def _run(curve, mph, radius=None, seconds=1.0, starts=0.0, roll=0.0, steering=True):
  out = None
  for _ in range(round(seconds / DT_MDL)):
    out = curve.update(_model(mph * MPH, radius, starts), roll, mph * MPH, steering)
  return out


class TestSteeringCurveSpeed(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.curve = SteeringCurveSpeed(_cp(), DT_MDL)

  def test_straight_and_easy_curves_do_nothing(self):
    for mph in (25, 35, 45):
      self.assertIsNone(_run(self.curve, mph))
      self.assertIsNone(_run(self.curve, mph, radius=450))

  def test_slows_to_what_the_steering_holds(self):
    for sign in (1, -1):
      self.curve.reset()
      target = _run(self.curve, 40, radius=sign * 190, starts=3.0)
      self.assertLess(target, 38 * MPH)
      self.assertGreaterEqual(target, 30 * MPH - 1e-6)
      self.assertLessEqual(target ** 2 / 190, 1.3)

  def test_never_more_than_10_mph(self):
    self.assertAlmostEqual(_run(self.curve, 45, radius=60), 35 * MPH, places=3)
    for mph in range(44, 25, -1):  # still the same curve while slowing
      self.assertGreaterEqual(_run(self.curve, mph, radius=60, seconds=0.5), 35 * MPH - 1e-6)

  def test_back_to_back_curves_share_the_10_mph(self):
    _run(self.curve, 45, radius=60)
    self.assertIsNone(_run(self.curve, 35))
    self.assertGreaterEqual(_run(self.curve, 35, radius=60), 35 * MPH - 1e-6)

  def test_off_above_50_mph_and_below_20(self):
    self.assertIsNone(_run(self.curve, 51, radius=100))
    self.assertIsNone(_run(self.curve, 65, radius=200))
    self.assertIsNone(_run(self.curve, 19, radius=20))

  def test_a_blip_does_nothing(self):
    self.assertIsNone(_run(self.curve, 40, radius=100, seconds=0.2))
    self.assertIsNone(_run(self.curve, 40, seconds=0.05))
    self.assertIsNone(_run(self.curve, 40, radius=100, seconds=0.2))

  def test_lets_go_after_the_curve(self):
    self.assertIsNotNone(_run(self.curve, 40, radius=150))
    self.assertIsNotNone(_run(self.curve, 34, seconds=0.4))
    self.assertIsNone(_run(self.curve, 34, seconds=0.2))

  def test_only_while_openpilot_steers(self):
    self.assertIsNotNone(_run(self.curve, 40, radius=150))
    self.assertIsNone(_run(self.curve, 40, radius=150, seconds=DT_MDL, steering=False))

  def test_banked_road_needs_less(self):
    flat = _run(self.curve, 40, radius=190)
    self.curve.reset()
    banked = _run(self.curve, 40, radius=190, roll=0.05)
    self.assertTrue(banked is None or banked > flat)

  def test_off_in_honda_mode_and_on_other_cars(self):
    for cp in (_cp(openpilot_longitudinal=False), _cp(car=CAR.HONDA_ACCORD)):
      self.assertIsNone(_run(SteeringCurveSpeed(cp, DT_MDL), 40, radius=100))

  def test_empty_model(self):
    empty = SimpleNamespace(position=SimpleNamespace(t=[]), velocity=SimpleNamespace(x=[]), orientationRate=SimpleNamespace(z=[]))
    self.assertIsNone(self.curve.update(empty, 0.0, 40 * MPH, True))

  def _planner_sm(self, radius, override=False):
    return {'carControl': SimpleNamespace(enabled=True, latActive=True, cruiseControl=SimpleNamespace(override=override)),
            'modelV2': _model(40 * MPH, radius), 'vehicleParameters': SimpleNamespace(roll=0.0), 'carState': SimpleNamespace(vEgo=40 * MPH)}

  def _planner(self, sm, v_cruise, openpilot_longitudinal=True):
    planner = SimpleNamespace(steering_curve_speed=SteeringCurveSpeed(_cp(openpilot_longitudinal), DT_MDL), output_v_target=v_cruise)
    for _ in range(10):
      out = LongitudinalPlannerSP.slow_for_steering(planner, sm, v_cruise, -0.5)
    return out, planner.output_v_target

  def test_planner_slows_and_brakes_a_bit_harder(self):
    (v_cruise, a_min), logged = self._planner(self._planner_sm(150), 42 * MPH)
    self.assertLess(v_cruise, 38 * MPH)
    self.assertEqual((a_min, logged), (CURVE_ACCEL_MIN, v_cruise))

  def test_planner_untouched_without_a_curve_or_in_honda_mode(self):
    for args in ((self._planner_sm(None), 42 * MPH), (self._planner_sm(150), 42 * MPH, False), (self._planner_sm(150, override=True), 42 * MPH),
                 (self._planner_sm(150), 25 * MPH)):
      self.assertEqual(self._planner(*args), ((args[1], -0.5), args[1]))

  def test_keeps_the_harder_stop_for_an_unresponsive_driver(self):
    planner = SimpleNamespace(steering_curve_speed=SteeringCurveSpeed(_cp(), DT_MDL), output_v_target=0.0)
    for _ in range(10):
      out = LongitudinalPlannerSP.slow_for_steering(planner, self._planner_sm(150), 0.0, -1.2)
    self.assertEqual(out, (0.0, -1.2))
