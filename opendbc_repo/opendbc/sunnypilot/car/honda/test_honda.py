"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import unittest

from opendbc.testing import parameterized

from opendbc.can import CANPacker, CANParser
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.structs import CarParams
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.hondacan import create_lkas_hud
from opendbc.car.honda.values import CAR, DBC
from opendbc.sunnypilot.car.honda.eps_mod import EpsModCarController

CarFw = CarParams.CarFw
AudibleAlert = structs.CarControl.HUDControl.AudibleAlert
VisualAlert = structs.CarControl.HUDControl.VisualAlert


class TestHondaEpsMod(unittest.TestCase):

  @parameterized("car_name, fw", [(CAR.HONDA_CIVIC, b'39990-TBA,A030\x00\x00'), (CAR.HONDA_CIVIC, b'39990-TBA-A030\x00\x00'),
                                  (CAR.HONDA_CLARITY, b'39990-TRW-A020\x00\x00'), (CAR.HONDA_CLARITY, b'39990,TRW,A020\x00\x00')])
  def test_eps_mod_fingerprint(self, car_name, fw):
    fingerprint = gen_empty_fingerprint()
    car_fw = [CarFw(ecu="eps", fwVersion=fw)]

    CarInterface = interfaces[car_name]
    CP = CarInterface.get_params(car_name, fingerprint, car_fw, False, False, False)
    _ = CarInterface.get_params_sp(CP, car_name, fingerprint, car_fw, False, False, False)

    self.assertFalse(CP.dashcamOnly)

  @parameterized("fw, expected", [(b'39990-TBA,A030\x00\x00', [3840, 2560, -2898, -3840]),  # modified: nonlinear lookup
                                  (b'39990-TBA-A030\x00\x00', None)])  # stock: no lookup, upstream STEER_MAX applies
  def test_eps_mod_apply_torque(self, fw, expected):
    car_name = CAR.HONDA_CIVIC
    fingerprint = gen_empty_fingerprint()
    car_fw = [CarFw(ecu="eps", fwVersion=fw)]

    CarInterface = interfaces[car_name]
    CP = CarInterface.get_params(car_name, fingerprint, car_fw, False, False, False)
    CP.carFw = car_fw
    CP_SP = CarInterface.get_params_sp(CP, car_name, fingerprint, car_fw, False, False, False)

    CC = EpsModCarController(CP, CP_SP)
    if expected is None:
      self.assertIsNone(CC.eps_mod_lookup)
      return
    for limited_torque, exp in zip([-1.0, -0.32, 0.5, 1.2], expected, strict=True):
      self.assertEqual(CC.get_apply_torque(limited_torque), exp)


class TestCivicLaneLines(unittest.TestCase):
  """What the dash shows: green while steering, gray for what the stock camera sees while off, blank while MADS is paused."""

  def hud(self, lat_active, dashed_lanes, camera_lines):
    CP = interfaces[CAR.HONDA_CIVIC_2022].get_params(CAR.HONDA_CIVIC_2022, gen_empty_fingerprint(), [], False, False, False)
    dbc = DBC[CP.carFingerprint][Bus.pt]
    msg = create_lkas_hud(CANPacker(dbc), 0, CP, None, lat_active, True, False, {"LKAS_PROBLEM": 0, "LANE_LINES": camera_lines}, dashed_lanes)[0]
    parser = CANParser(dbc, [("LKAS_HUD", 10)], 0)
    parser.update([(1, [msg])])
    v = parser.vl["LKAS_HUD"]
    return v["SOLID_LANES"], v["DASHED_LANES"], v["LANE_LINES"]

  @parameterized("lat_active, paused, camera_lines, expected", [
    (True, False, 0, (1, 1, 3)), (True, False, 3, (1, 1, 3)),  # steering: green
    (False, True, 3, (0, 0, 3)),  # MADS on but paused: blank
    (False, False, 0, (0, 0, 3)),  # off, no lanes: blank
    (False, False, 1, (0, 1, 1)), (False, False, 2, (0, 1, 2)), (False, False, 3, (0, 1, 3)),  # off: gray, only the side it sees
  ])
  def test_lane_lines(self, lat_active, paused, camera_lines, expected):
    self.assertEqual(self.hud(lat_active, paused, camera_lines), expected)


class TestCivicBeep(unittest.TestCase):
  """The raw bytes, so a wrong bit in the DBC can't hide. The stock camera beeps with 5 in byte 2."""

  @parameterized("audible, steer_required, expected", [(AudibleAlert.none, False, (0, 0)), (AudibleAlert.none, True, (1, 0)),
                                                       (AudibleAlert.prompt, True, (1, 5)), (AudibleAlert.prompt, False, (0, 5))])
  def test_beep(self, audible, steer_required, expected):
    CarInterface = interfaces[CAR.HONDA_CIVIC_2022]
    CP = CarInterface.get_params(CAR.HONDA_CIVIC_2022, gen_empty_fingerprint(), [], False, False, False)
    CP_SP = CarInterface.get_params_sp(CP, CAR.HONDA_CIVIC_2022, gen_empty_fingerprint(), [], False, False, False)
    CI = CarInterface(CP, CP_SP)
    CC = structs.CarControl()
    CC.hudControl.audibleAlert = audible
    CC.hudControl.visualAlert = VisualAlert.steerRequired if steer_required else VisualAlert.none
    CI.update([])
    _, sends = CI.apply(CC.as_reader(), structs.CarControlSP())
    dat = next(m[1] for m in sends if m[0] == 0x33D)
    self.assertEqual((dat[1] & 1, dat[2]), expected)
