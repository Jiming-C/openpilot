import unittest
from types import SimpleNamespace as NS

from opendbc.can import CANPacker, CANParser
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.carcontroller import CarController
from opendbc.car.honda.carstate import CRUISE_ON_FRAMES, CarState
from opendbc.car.honda.values import CAR, CruiseButtons, HondaFlags

DBC = "honda_bosch_radarless_generated"


def car_state(frames_since_press=1000, seen=True):
  CS = CarState.__new__(CarState)
  CS.set_resume_frames, CS.camera_acc_seen = frames_since_press, seen
  CS.camera_cruise = CS.camera_acc_blocked = False
  CS.cruise_buttons = CS.cruise_setting = 0
  return CS


class TestCameraCruise(unittest.TestCase):
  def setUp(self):
    self.CC = CarController.__new__(CarController)
    self.CC.packer, self.CC.CAN, self.CC.camera_cancel_frames = CANPacker(DBC), NS(camera=2, pt=0), 0
    self.CC.CP = NS(flags=HondaFlags.BOSCH_RADARLESS)

  def presses(self, CS, frames, enabled=False):
    return [bool(self.CC.cancel_camera_cruise(CS, enabled)) for _ in range(frames)]

  def test_cruise_needs_a_press(self):
    CS = car_state(frames_since_press=15)
    CS.update_camera_cruise(True, -1.0, False)
    self.assertTrue(CS.camera_cruise and CS.camera_acc_blocked)
    CS.set_resume_frames = 5000
    CS.update_camera_cruise(True, -1.0, False)
    self.assertTrue(CS.camera_cruise)  # stays cruise until it turns off
    CS.update_camera_cruise(False, 0.0, False)
    self.assertFalse(CS.camera_cruise or CS.camera_acc_blocked)

  def test_braking_without_a_press_is_let_through(self):
    CS = car_state(frames_since_press=CRUISE_ON_FRAMES)
    CS.update_camera_cruise(True, -8.0, False)
    self.assertFalse(CS.camera_cruise or CS.camera_acc_blocked)
    self.assertFalse(any(self.presses(CS, 100)))

  def test_speeding_up_is_always_held_back(self):
    CS = car_state()
    for control_on in (False, True):
      CS.update_camera_cruise(control_on, 0.01, False)
      self.assertTrue(CS.camera_acc_blocked)

  def test_already_on_at_the_start_counts_as_cruise(self):
    CS = car_state(seen=False)
    CS.update_camera_cruise(True, 0.0, False)
    self.assertTrue(CS.camera_cruise)

  def test_cancels_in_short_presses_until_it_is_off(self):
    CS = car_state()
    self.assertFalse(any(self.presses(CS, 100)))
    CS.camera_cruise = True
    self.assertEqual(self.presses(CS, 120), [False] * 20 + ([True] * 25 + [False] * 25) * 2)
    CS.camera_cruise = False
    self.assertFalse(any(self.presses(CS, 100)))

  def test_waits_for_the_drivers_buttons(self):
    CS = car_state()
    CS.camera_cruise = True
    for button, setting in ((CruiseButtons.DECEL_SET, 0), (CruiseButtons.RES_ACCEL, 0), (0, 1), (0, 3)):
      CS.cruise_buttons, CS.cruise_setting = button, setting
      self.assertFalse(any(self.presses(CS, 30)))
    CS.cruise_buttons = CS.cruise_setting = 0
    self.assertTrue(any(self.presses(CS, 30)))

  def test_the_press_is_cancel_to_the_camera(self):
    CS = car_state()
    CS.camera_cruise = True
    self.presses(CS, 20)
    msg = self.CC.cancel_camera_cruise(CS, False)[0]
    self.assertEqual((msg[0], msg[2]), (0x296, 2))
    cp = CANParser(DBC, [("SCM_BUTTONS", 0)], 2)
    cp.update([(1, [msg])])
    self.assertEqual(cp.vl["SCM_BUTTONS"]["CRUISE_BUTTONS"], CruiseButtons.CANCEL)
    self.assertEqual(cp.vl["SCM_BUTTONS"]["CRUISE_SETTING"], 0)


class TestCameraCruiseOnTheCar(unittest.TestCase):
  """The real car interface, from a cold first frame."""
  def setUp(self):
    self.packer, self.t, self.n = CANPacker(DBC), 0, 0

  def start(self, openpilot_long):
    CarInterface = interfaces[CAR.HONDA_CIVIC_2022]
    args = (CAR.HONDA_CIVIC_2022, gen_empty_fingerprint(), [], openpilot_long, False, False)
    CP = CarInterface.get_params(*args)
    self.assertEqual(CP.openpilotLongitudinalControl, openpilot_long)
    self.CI = CarInterface(CP, CarInterface.get_params_sp(CP, *args))

  def frames(self, count, control_on=False, accel=0.0, button=0, enabled=False, faulted=False):
    """Returns (ACC_CONTROL messages sent to the car, cancel presses sent to the camera)."""
    acc, cancel = 0, 0
    for _ in range(count):
      msgs = [self.packer.make_can_msg("SCM_BUTTONS", 0, {"CRUISE_BUTTONS": button}),
              self.packer.make_can_msg("ACC_CONTROL", 2, {"CONTROL_ON": control_on, "ACCEL_COMMAND": accel, "ACC_FAULTED": faulted})]
      self.t += 10_000_000
      self.CI.update([(self.t, msgs)])
      CC = structs.CarControl()
      CC.enabled = enabled
      _, sends = self.CI.apply(CC.as_reader(), structs.CarControlSP(), self.t)
      acc += sum(m[0] == 0x1C8 and m[2] == 0 for m in sends)
      cancel += sum(m[0] == 0x296 and m[2] == 2 for m in sends)
    return acc, cancel

  def test_first_frame_with_nothing_received(self):
    for openpilot_long in (True, False):
      self.start(openpilot_long)
      self.CI.update([])
      self.CI.apply(structs.CarControl().as_reader(), structs.CarControlSP())

  def test_quiet_while_off(self):
    self.start(True)
    self.assertEqual(self.frames(100), (0, 0))

  def test_sends_while_engaged(self):
    self.start(True)
    self.frames(10)
    self.assertEqual(self.frames(100, enabled=True)[0], 50)

  def test_turns_the_cameras_cruise_off(self):
    self.start(True)
    self.frames(50)
    self.frames(15, button=CruiseButtons.DECEL_SET)
    self.assertEqual(self.frames(5, control_on=True, accel=0.5, button=CruiseButtons.DECEL_SET)[1], 0)
    acc, cancel = self.frames(100, control_on=True, accel=0.5, enabled=True)
    self.assertEqual((acc, cancel), (50, 0))  # not while openpilot drives
    acc, cancel = self.frames(100, control_on=True, accel=0.5)
    self.assertEqual(acc, 50)  # openpilot's message replaces the camera's
    self.assertGreater(cancel, 20)
    self.frames(2)
    self.assertEqual(self.frames(100), (0, 0))

  def test_sends_from_the_press_on(self):
    """The panda blocks the camera's message from the press on: nobody sending for 0.26 s faults the car."""
    self.start(True)
    self.frames(100)
    self.assertGreaterEqual(self.frames(10, button=CruiseButtons.DECEL_SET)[0], 4)
    self.assertGreaterEqual(self.frames(CRUISE_ON_FRAMES)[0], CRUISE_ON_FRAMES // 2 - 1)
    self.assertEqual(self.frames(100), (0, 0))

  def test_steps_aside_for_braking(self):
    self.start(True)
    self.frames(100)
    self.assertEqual(self.frames(100, control_on=True, accel=-8.0), (0, 0))

  def test_no_cancel_while_engaging(self):
    """openpilot takes a moment to engage after the button is let go."""
    self.start(True)
    self.frames(50)
    self.frames(20, button=CruiseButtons.DECEL_SET)
    self.assertEqual(self.frames(10, control_on=True, accel=0.5)[1], 0)
    self.assertEqual(self.frames(100, control_on=True, accel=0.5, enabled=True)[1], 0)

  def test_sends_while_the_camera_is_faulted(self):
    """The panda holds a fault back, so somebody else has to send."""
    self.start(True)
    self.frames(100)
    acc, cancel = self.frames(100, faulted=True)
    self.assertGreaterEqual(acc, 49)
    self.assertEqual(cancel, 0)
    self.frames(2)
    self.assertEqual(self.frames(100), (0, 0))

  def test_honda_mode_is_untouched(self):
    self.start(False)
    self.frames(50)
    self.frames(15, button=CruiseButtons.DECEL_SET)
    self.assertEqual(self.frames(100, control_on=True, accel=0.5), (0, 0))


if __name__ == "__main__":
  unittest.main()
