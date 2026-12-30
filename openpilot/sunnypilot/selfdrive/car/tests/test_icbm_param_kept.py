import unittest
from types import SimpleNamespace

from opendbc.car import structs
from openpilot.sunnypilot.selfdrive.car.interfaces import _cleanup_unsupported_params, _initialize_intelligent_cruise_button_management

ICBM, VISION = "IntelligentCruiseButtonManagement", "SmartCruiseControlVision"


class FakeParams:
  def __init__(self, on):
    self.on = set(on)

  def get_bool(self, key):
    return key in self.on

  def remove(self, key):
    self.on.discard(key)

  def put_bool(self, key, val, block=False):
    (self.on.add if val else self.on.discard)(key)

  def get(self, key, return_default=False):
    return 0

  def put(self, key, val, block=False):
    pass


def boot(params, op_long, available=True):
  CP = structs.CarParams(brand="honda", pcmCruise=not op_long, openpilotLongitudinalControl=op_long,
                         steerControlType=structs.CarParams.SteerControlType.torque)
  CP_SP = structs.CarParamsSP(pcmCruiseSpeed=True, intelligentCruiseButtonManagementAvailable=available)
  _initialize_intelligent_cruise_button_management(CP, CP_SP, params)
  _cleanup_unsupported_params(CP, CP_SP, params)
  return CP_SP


class TestModelSpeedSettingKept(unittest.TestCase):
  def test_survives_alpha_long(self):
    params = FakeParams([ICBM, VISION])
    self.assertFalse(boot(params, op_long=False).pcmCruiseSpeed)
    # openpilot has the gas and brakes: no button presses, but the setting stays
    self.assertTrue(boot(params, op_long=True).pcmCruiseSpeed)
    self.assertEqual(params.on, {ICBM, VISION})
    self.assertFalse(boot(params, op_long=False).pcmCruiseSpeed)
    self.assertEqual(params.on, {ICBM, VISION})

  def test_cleared_when_the_car_cant(self):
    params = FakeParams([ICBM, VISION])
    self.assertTrue(boot(params, op_long=False, available=False).pcmCruiseSpeed)
    self.assertEqual(params.on, set())

  def test_ui_keeps_it_when_alpha_long_is_switched_on(self):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP

    params = FakeParams([ICBM, VISION])
    ui = SimpleNamespace(params=params, CP=None, CP_SP=SimpleNamespace(intelligentCruiseButtonManagementAvailable=True), has_icbm=True,
                         has_longitudinal_control=True)
    UIStateSP._enforce_constraints(ui)
    self.assertFalse(ui.has_icbm)
    self.assertEqual(params.on, {ICBM, VISION})

    # and back off, as update_params does it
    ui.has_longitudinal_control, ui.has_icbm = False, params.get_bool(ICBM)
    UIStateSP._enforce_constraints(ui)
    self.assertTrue(ui.has_icbm)
    self.assertEqual(params.on, {ICBM, VISION})


if __name__ == "__main__":
  unittest.main()
