from types import SimpleNamespace

import numpy as np

from opendbc.car.honda.values import CAR
from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib import catch_up
from openpilot.sunnypilot.selfdrive.controls.lib.catch_up import CatchUp, ButtonType

T = np.array(ModelConstants.T_IDXS)
SPEED = 44 * CV.MPH_TO_MS
SET = 55 * CV.MPH_TO_MS


class Car:
  def __init__(self, openpilot_longitudinal=True, fingerprint=CAR.HONDA_CIVIC_2022, toggle=0):
    self.catch_up = CatchUp(SimpleNamespace(openpilotLongitudinalControl=openpilot_longitudinal, carFingerprint=fingerprint))
    self.toggle = toggle
    self.v_ego, self.v_cruise, self.a_model = SPEED, SET, 0.05
    self.plan_slowdown = 0.0  # m/s by the end of the plan
    self.curvature = 0.0
    self.rpm = 2200.0
    self.left_blinker, self.right_blinker = False, False
    self.engaged, self.override, self.gas, self.brake, self.should_stop = True, False, False, False, False
    self.lead = SimpleNamespace(present=False, dRel=0.0, vRel=0.0)

  def tap(self, button=ButtonType.accelCruise):
    self.toggle ^= 1 << button

  def step(self, seconds=DT_MDL):
    out = []
    for _ in range(round(seconds / DT_MDL)):
      v = self.v_ego - self.plan_slowdown * T / T[-1]
      model = SimpleNamespace(action=SimpleNamespace(desiredAcceleration=self.a_model, shouldStop=self.should_stop),
                              velocity=SimpleNamespace(t=T, x=v), orientationRate=SimpleNamespace(z=self.curvature * v))
      sm = {'carState': SimpleNamespace(vEgo=self.v_ego, gasPressed=self.gas, brakePressed=self.brake,
                                        leftBlinker=self.left_blinker, rightBlinker=self.right_blinker),
            'carControl': SimpleNamespace(longActive=self.engaged, cruiseControl=SimpleNamespace(override=self.override)),
            'selfdriveStateSP': SimpleNamespace(buttonsReleaseToggle=self.toggle), 'modelV2': model,
            'carStateSP': SimpleNamespace(engineRpm=self.rpm),
            'radarState': SimpleNamespace(leadOne=self.lead, leadTwo=SimpleNamespace(present=False, dRel=0.0, vRel=0.0))}
      out.append(self.catch_up.update(sm, self.v_cruise, self.a_model))
    return out

  def catching_up(self):
    self.step(1.0)
    self.tap()
    self.step(2.0)
    assert self.catch_up.active
    return self


class TestCatchUp(OpenpilotTestCase):
  def test_no_tap_changes_nothing(self):
    car = Car()
    self.assertEqual(set(car.step(5.0)), {car.a_model})

  def test_tap_eases_in(self):
    car = Car()
    car.step(1.0)
    car.tap()
    accel = car.step(3.0)
    self.assertLessEqual(max(np.diff([car.a_model, *accel])), catch_up.JERK * DT_MDL + 1e-6)
    self.assertAlmostEqual(accel[-1], catch_up.ACCEL)

  def test_button_state_at_start_is_not_a_tap(self):
    car = Car(toggle=1 << ButtonType.accelCruise)
    self.assertEqual(set(car.step(3.0)), {car.a_model})

  def test_never_less_than_the_model(self):
    car = Car().catching_up()
    car.a_model = 1.2
    self.assertEqual(car.step()[0], 1.2)

  def test_tap_that_turns_cruise_on(self):
    car = Car()
    car.engaged = False
    car.step(1.0)
    car.tap()
    car.step(0.3)
    self.assertFalse(car.catch_up.active)
    car.engaged = True
    car.step(0.3)
    self.assertTrue(car.catch_up.active)

  def test_old_tap_expires(self):
    car = Car()
    car.engaged = False
    car.tap()
    car.step(catch_up.TAP_TIME + 0.1)
    car.engaged = True
    car.step(1.0)
    self.assertFalse(car.catch_up.active)

  def test_tap_waits_for_the_car_ahead_to_leave(self):
    car = Car()
    car.lead = SimpleNamespace(present=True, dRel=60.0, vRel=0.0)
    car.step(1.0)
    car.tap()
    car.step(1.5)
    self.assertFalse(car.catch_up.active)
    car.lead = SimpleNamespace(present=False, dRel=0.0, vRel=0.0)
    car.step(0.5)
    self.assertTrue(car.catch_up.active)

  @parameterized.expand([("set",), ("brake",)])
  def test_waiting_tap_is_dropped(self, name):
    car = Car()
    car.lead = SimpleNamespace(present=True, dRel=60.0, vRel=0.0)
    car.step(1.0)
    car.tap()
    car.step(0.5)
    if name == "set":
      car.tap(ButtonType.decelCruise)
    car.brake = name == "brake"
    car.step(0.1)
    car.brake = False
    car.lead = SimpleNamespace(present=False, dRel=0.0, vRel=0.0)
    car.step(1.0)
    self.assertFalse(car.catch_up.active)

  @parameterized.expand([("engaged", False), ("override", True), ("gas", True), ("brake", True), ("left_blinker", True),
                         ("right_blinker", True), ("should_stop", True), ("a_model", -0.4)])
  def test_stops_at_once_and_stays_off(self, name, value):
    car = Car().catching_up()
    before = getattr(car, name)
    setattr(car, name, value)
    self.assertEqual(car.step()[0], car.a_model)
    setattr(car, name, before)
    self.assertEqual(set(car.step(3.0)), {car.a_model})

  def test_set_button_stops_it(self):
    car = Car().catching_up()
    car.tap(ButtonType.decelCruise)
    self.assertEqual(car.step()[0], car.a_model)
    self.assertFalse(car.catch_up.active)

  @parameterized.expand([("near", 80.0, 3.0), ("closing", 140.0, -15.0)])
  def test_car_ahead(self, _, distance, speed):
    lead = SimpleNamespace(present=True, dRel=distance, vRel=speed)
    car = Car().catching_up()
    car.lead = lead
    car.step(catch_up.CONFIRM_TIME)
    self.assertFalse(car.catch_up.active)
    self.assertEqual(car.step()[0], car.a_model)

    car = Car()
    car.lead = lead
    car.step(1.0)
    car.tap()
    self.assertEqual(set(car.step(3.0)), {car.a_model})

  @parameterized.expand([("rpm", 1400.0), ("curvature", 1 / 500), ("curvature", -1 / 500), ("plan_slowdown", 2.0), ("a_model", -0.2)])
  def test_curve_or_slower_model(self, name, value):
    car = Car().catching_up()
    setattr(car, name, value)
    car.step(catch_up.CONFIRM_TIME)
    self.assertFalse(car.catch_up.active)
    self.assertEqual(car.step()[0], car.a_model)

  def test_one_bad_frame_is_ignored(self):
    car = Car().catching_up()
    car.lead = SimpleNamespace(present=True, dRel=60.0, vRel=0.0)
    car.step()
    car.lead = SimpleNamespace(present=False, dRel=0.0, vRel=0.0)
    self.assertAlmostEqual(car.step()[0], catch_up.ACCEL)

  def test_ends_at_the_set_speed(self):
    car = Car().catching_up()
    car.v_ego = SET - 0.3
    accel = car.step(1.0)
    self.assertFalse(car.catch_up.active)
    self.assertGreaterEqual(min(np.diff(accel)), -catch_up.JERK_OUT * DT_MDL - 1e-6)
    self.assertEqual(accel[-1], car.a_model)

  @parameterized.expand([(SPEED, SPEED + 1.0), (20 * CV.MPH_TO_MS, SET)])
  def test_tap_near_the_set_speed_or_too_slow(self, v_ego, v_cruise):
    car = Car()
    car.v_ego, car.v_cruise = v_ego, v_cruise
    car.step(1.0)
    car.tap()
    self.assertEqual(set(car.step(3.0)), {car.a_model})

  def test_takes_another_tap_after_a_while(self):
    car = Car().catching_up()
    car.step(catch_up.MAX_TIME + 1.0)
    self.assertFalse(car.catch_up.active)
    car.tap()
    car.step(1.0)
    self.assertTrue(car.catch_up.active)

  @parameterized.expand([(False, CAR.HONDA_CIVIC_2022), (True, CAR.HONDA_ACCORD)])
  def test_off_with_honda_cruise_or_another_car(self, openpilot_longitudinal, fingerprint):
    car = Car(openpilot_longitudinal, fingerprint)
    car.step(1.0)
    car.tap()
    self.assertEqual(set(car.step(3.0)), {car.a_model})
