from types import SimpleNamespace

import numpy as np

from openpilot.common.constants import CV
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.model_set_speed import MIN_SET_SPEED, ModelSetSpeed

V_EGO = 60 * CV.MPH_TO_MS
V_MAX = 65 * CV.MPH_TO_MS


def model(v0: float, accel: float):
  speeds = np.maximum(0.0, v0 + accel * np.array(ModelConstants.T_IDXS)).tolist()
  return SimpleNamespace(velocity=SimpleNamespace(x=speeds), action=SimpleNamespace(desiredAcceleration=accel))


def run(c, accel, secs=2.0, v_ego=V_EGO, v0=None, a_ego=None, v_max=V_MAX, lead=False, active=True, override=False):
  for _ in range(int(secs * 20)):
    out = c.update(model(v_ego if v0 is None else v0, accel), accel, v_ego, v_ego, accel if a_ego is None else a_ego, v_max, lead, active, override)
  return out


class TestModelSetSpeed(OpenpilotTestCase):
  def test_steady_plan_keeps_the_drivers_speed(self):
    self.assertIsNone(run(ModelSetSpeed(), 0.0))

  def test_model_misreading_the_current_speed_is_not_a_slowdown(self):
    self.assertIsNone(run(ModelSetSpeed(), 0.0, v0=V_EGO - 5 * CV.MPH_TO_MS))

  def test_slows_when_the_plan_slows(self):
    out = run(ModelSetSpeed(), -1.0)
    self.assertLess(out, V_EGO - 3.0)

  def test_never_above_the_drivers_speed_or_below_the_floor(self):
    for accel in np.linspace(-3.5, 2.0, 12):
      for v_ego in (5.0, 15.0, V_EGO, 40.0):
        out = run(ModelSetSpeed(), accel, v_ego=v_ego)
        self.assertTrue(out is None or MIN_SET_SPEED <= out < V_MAX, (accel, v_ego, out))

  def test_comes_back_to_the_drivers_speed(self):
    c = ModelSetSpeed()
    self.assertIsNotNone(run(c, -1.0))
    self.assertIsNone(run(c, 0.8, secs=10))

  def test_comes_back_when_the_model_is_content(self):
    c = ModelSetSpeed()
    v = run(c, -1.0)
    for _ in range(90 * 20):
      v = c.update(model(v, 0.0), 0.0, v, v, 0.0, V_MAX, False, True)
      if v is None:
        return
    self.fail("set speed stayed low")

  def test_plus_button_releases(self):
    c = ModelSetSpeed()
    self.assertIsNotNone(run(c, -1.0))
    self.assertIsNone(run(c, 0.0, secs=0.05, v_max=V_MAX + 1 * CV.MPH_TO_MS))

  def test_reset_when_cruise_is_off(self):
    c = ModelSetSpeed()
    run(c, -1.0)
    self.assertIsNone(run(c, -1.0, secs=0.05, active=False))
    self.assertFalse(c.brake_needed)

  def test_gas_holds_the_target(self):
    c = ModelSetSpeed()
    out = run(c, -1.0)
    self.assertEqual(run(c, 1.0, secs=5, override=True), out)

  def test_brake_alert_for_a_stop_without_a_lead(self):
    c = ModelSetSpeed()
    run(c, -2.8, a_ego=-0.5)
    self.assertTrue(c.brake_needed)
    run(c, 0.0, secs=0.1)
    self.assertFalse(c.brake_needed)

  def test_bad_model_output_is_ignored(self):
    empty = SimpleNamespace(velocity=SimpleNamespace(x=[]), action=SimpleNamespace(desiredAcceleration=0.0))
    self.assertIsNone(ModelSetSpeed().update(empty, 0.0, V_EGO, V_EGO, 0.0, V_MAX, False, True))
