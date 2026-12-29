from types import SimpleNamespace

from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.controller import SEND_BUTTONS, State, IntelligentCruiseButtonManagement


def drive(target, start, step, secs=20):
  """Runs the button logic against a car that moves its set speed by `step` mph, five times a second."""
  icbm = IntelligentCruiseButtonManagement(None, SimpleNamespace(pcmCruiseSpeed=False))
  CC = SimpleNamespace(enabled=True, cruiseControl=SimpleNamespace(override=False, cancel=False, resume=False))
  dash, moves = start, []
  for i in range(secs * 100):
    CS = SimpleNamespace(cruiseState=SimpleNamespace(speedCluster=dash * CV.MPH_TO_MS), buttonEvents=[])
    icbm.run(CS, CC, SimpleNamespace(vTarget=target(i / 100) * CV.MPH_TO_MS), False)
    if i % 20 == 0 and icbm.cruise_button in SEND_BUTTONS.values():
      dash += step if icbm.cruise_button == SEND_BUTTONS[State.increasing] else -step
      moves.append(dash)
  return dash, moves


class TestICBMSteps(OpenpilotTestCase):
  @parameterized.expand([(52, 65), (65, 52), (47, 60), (61, 60)])
  def test_one_mph_steps_hit_the_target(self, target, start):
    dash, moves = drive(lambda t: target, start, 1)
    self.assertEqual(dash, target)
    self.assertEqual(len(moves), abs(target - start))

  @parameterized.expand([(52, 65), (63, 50), (47, 60), (61, 60)])
  def test_five_mph_steps_settle_below_the_target(self, target, start):
    dash, moves = drive(lambda t: target, start, 5)
    self.assertTrue(target - 5 < dash <= target, dash)
    self.assertLessEqual(len(moves), 5)

  @parameterized.expand([(1,), (5,)])
  def test_target_rising_during_a_decrease(self, step):
    dash, _ = drive(lambda t: 50 if t < 1 else 65, 65, step)
    self.assertEqual(dash, 65)

  def test_a_new_target_moves_it_again(self):
    dash, _ = drive(lambda t: 52 if t < 10 else 60, 65, 5)
    self.assertEqual(dash, 60)
