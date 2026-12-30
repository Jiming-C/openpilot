from types import SimpleNamespace

from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET, VCruiseHelper
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.controller import SEND_BUTTONS, State, IntelligentCruiseButtonManagement

ButtonType = car.CarState.ButtonEvent.Type
UP, DOWN = SEND_BUTTONS[State.increasing], SEND_BUTTONS[State.decreasing]
SHOW_DELAY = 25  # frames from a press to the dash showing it


class Car:
  """Stock ACC that owns the set speed, with the real set speed and button code in the loop."""
  def __init__(self, step=1, deaf=False):
    CP = structs.CarParams(brand="honda", pcmCruise=True, openpilotLongitudinalControl=False).as_reader()
    CP_SP = custom.CarParamsSP(pcmCruiseSpeed=False).as_reader()
    self.helper, self.icbm = VCruiseHelper(CP, CP_SP), IntelligentCruiseButtonManagement(CP, CP_SP)
    self.step, self.deaf = step, deaf
    self.dash, self.enabled, self.pending, self.sent, self.pressed_for = 0, False, [], [], 0
    self.taps = []  # (button, frames held)

  def run(self, secs, target=None, button=None, pressed=False, dash=None):
    for i in range(int(secs * 100)):
      self.pending = [(n - 1, d) for n, d in self.pending]
      for n, d in self.pending:
        if n <= 0:
          self.dash = d
      self.pending = [x for x in self.pending if x[0] > 0]
      if dash is not None and i == SHOW_DELAY:
        self.dash = dash
      events = [{"type": button, "pressed": pressed}] if button is not None and i == 0 else []
      v = self.dash * CV.MPH_TO_MS
      CS = car.CarState(vEgo=20., buttonEvents=events, cruiseState={"available": True, "enabled": self.enabled, "speed": v, "speedCluster": v})
      self.helper.update_v_cruise(CS.as_reader(), self.enabled, False)
      CS.vCruise = float(self.helper.v_cruise_kph)
      cap = min(CS.vCruise, V_CRUISE_MAX) * CV.KPH_TO_MS
      plan = SimpleNamespace(vTarget=cap if target is None else min(cap, target * CV.MPH_TO_MS))
      self.icbm.run(CS.as_reader(), car.CarControl(enabled=self.enabled).as_reader(), plan, False)
      b = self.icbm.cruise_button
      self.sent.append(b)
      if b in (UP, DOWN):
        self.pressed_for += 1
      elif self.pressed_for:
        last = self.sent[-2]
        self.taps.append((last, self.pressed_for))
        if not self.deaf:
          self.pending.append((SHOW_DELAY, self.dash + (self.step if last == UP else -self.step)))
        self.pressed_for = 0

  def tap(self, button, dash, target=None):
    self.run(0.1, target, button, True)
    self.run(1.5, target, button, False, dash)

  def engage(self, dash):
    self.enabled = True
    self.run(1.5, dash=dash)

  @property
  def cap(self):
    return round(self.helper.v_cruise_kph * CV.KPH_TO_MPH)


class TestICBM(OpenpilotTestCase):
  def test_first_set_of_the_drive(self):
    # the dash shows nothing yet when cruise engages: this used to press + toward 90 mph
    c = Car()
    c.run(1)
    c.engage(46)
    c.run(10)
    self.assertEqual((c.cap, c.dash, c.taps), (46, 46, []))

  def test_no_set_speed_no_presses(self):
    c = Car()
    c.enabled = True
    c.run(5)
    self.assertEqual((c.helper.v_cruise_kph, c.taps), (V_CRUISE_UNSET, []))

  def test_set_lower_than_last_time(self):
    # the dash still shows the old 60 for a moment: this used to press + back toward it
    c = Car()
    c.dash = 60
    c.run(1)
    c.engage(29)
    c.run(10)
    self.assertEqual((c.cap, c.dash, c.taps), (29, 29, []))

  def test_driver_buttons_set_the_cap(self):
    c = Car()
    c.engage(50)
    for button, dash in ((ButtonType.accelCruise, 55), (ButtonType.accelCruise, 56), (ButtonType.decelCruise, 55)):
      c.tap(button, dash)
      self.assertEqual((c.cap, c.taps), (dash, []))

  def test_plus_while_lowered_gives_the_drivers_speed_back(self):
    c = Car()
    c.engage(60)
    c.run(20, target=45)
    self.assertEqual((c.cap, c.dash), (60, 45))
    c.tap(ButtonType.accelCruise, 46)
    self.assertEqual(c.cap, 60)
    c.run(20)
    self.assertEqual(c.dash, 60)

  def test_minus_while_lowered_keeps_it_there(self):
    c = Car()
    c.engage(60)
    c.run(20, target=45)
    c.tap(ButtonType.decelCruise, 44)
    c.run(10)
    self.assertEqual((c.cap, c.dash), (44, 44))

  @parameterized.expand([(52, 65), (47, 60), (60, 61)])
  def test_down_and_back_up_in_taps(self, target, start):
    c = Car()
    c.engage(start)
    c.run(20, target=target)
    self.assertEqual(c.dash, target)
    self.assertEqual(len(c.taps), start - target)
    c.run(20)
    self.assertEqual(c.dash, start)
    self.assertTrue(all(10 <= n <= 20 for _, n in c.taps), c.taps)

  @parameterized.expand([(52, 65), (63, 70), (47, 60)])
  def test_five_mph_steps_settle_below_the_target(self, target, start):
    c = Car(step=5)
    c.engage(start)
    c.run(20, target=target)
    self.assertTrue(target - 5 < c.dash <= target, c.dash)
    self.assertLessEqual(len(c.taps), 4)

  @parameterized.expand([(3, 60, 44), (4, 60, 47), (5, 60, 45), (5, 62, 48)])
  def test_big_steps_never_pass_the_drivers_speed(self, step, cap, target):
    c = Car(step=step)
    c.engage(cap)
    c.run(20, target=target)
    top = 0
    for _ in range(300):
      c.run(0.1)
      top = max(top, c.dash)
    self.assertLessEqual(top, cap)
    self.assertGreater(c.dash, cap - step)

  def test_takes_a_break_when_the_car_ignores_it(self):
    c = Car(deaf=True)
    c.engage(60)
    c.run(6, target=45)
    self.assertEqual(len(c.taps), 5)
    c.tap(ButtonType.decelCruise, 59, target=45)  # a driver press starts over right away
    c.run(6, target=45)
    self.assertEqual(len(c.taps), 10)

  def test_tries_again_after_the_break(self):
    c = Car(deaf=True)
    c.engage(60)
    c.run(30, target=45)
    self.assertGreater(len(c.taps), 5)
    self.assertLessEqual(len(c.taps), 20)  # never a steady stream
    c.deaf = False  # Honda listens again
    c.run(60, target=45)
    self.assertEqual(c.dash, 45)

  def test_no_late_taps_once_nothing_is_wanted(self):
    c = Car(deaf=True)
    c.engage(60)
    c.run(6, target=45)
    n = len(c.taps)
    c.run(30, target=60)
    self.assertEqual(len(c.taps), n)
