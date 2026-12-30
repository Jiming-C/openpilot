from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import CarSpecificEventsSP

ButtonType = car.CarState.ButtonEvent.Type
EventNameSP = custom.OnroadEventSP.EventName
DROPPED = EventNameSP.stockCruiseDropped
MPH = 0.44704


class TestCruiseDropped(OpenpilotTestCase):
  def drop(self, **last):
    ev = CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=True).as_reader(), custom.CarParamsSP().as_reader())
    n = 0
    for i in range(400):
      on = i < 300
      CS = car.CarState(cruiseState={"enabled": on, "available": True}, **(last if i == 295 else {}))
      n += DROPPED in ev.update(CS.as_reader(), Events()).names
    return n

  def test_alerts_once_when_the_car_quits(self):
    self.assertEqual(self.drop(), 1)

  @parameterized.expand([({"gasPressed": True},), ({"brakePressed": True},), ({"buttonEvents": [{"type": "cancel", "pressed": True}]},),
                         ({"buttonEvents": [{"type": "mainCruise", "pressed": True}]},)])
  def test_quiet_when_the_driver_did_it(self, last):
    self.assertEqual(self.drop(**last), 0)

  def test_quiet_when_we_canceled(self):
    # gas over a second ago, Honda only now listens to our cancel
    ev = CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=True).as_reader(), custom.CarParamsSP().as_reader())
    for i in range(400):
      CS = car.CarState(cruiseState={"enabled": i < 300, "available": True}, gasPressed=i < 30)
      self.assertNotIn(DROPPED, ev.update(CS.as_reader(), Events(), cancel=20 < i < 300).names)


  def test_says_when_our_cancel_is_ignored(self):
    ev = CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=True).as_reader(), custom.CarParamsSP().as_reader())
    CS = car.CarState(cruiseState={"enabled": True, "available": True}).as_reader()
    fired = [EventNameSP.stockCruiseStillOn in ev.update(CS, Events(), cancel=True).names for _ in range(300)]
    self.assertEqual(fired.index(True), 100)
    self.assertTrue(all(fired[100:]))
    self.assertEqual(ev.update(CS, Events()).names, [])


  @parameterized.expand([(33, -1.5, True, False, True), (33, -.5, True, False, False), (40, -1.5, True, False, False),
                         (33, -1.5, False, False, False), (33, -1.5, True, True, False)])
  def test_warns_before_the_low_speed_cutoff(self, mph, accel, cruise, brake, expected):
    ev = CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=True).as_reader(), custom.CarParamsSP().as_reader())
    CS = car.CarState(cruiseState={"enabled": cruise, "available": True}, vEgo=mph * MPH, aEgo=accel, brakePressed=brake)
    self.assertEqual(EventNameSP.stockCruiseLowSpeed in ev.update(CS.as_reader(), Events()).names, expected)


  def test_openpilot_longitudinal_stays_quiet(self):
    # openpilot holds cancel the whole time then, and brakes through 34 mph for every stop
    ev = CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=False, openpilotLongitudinalControl=True).as_reader(),
                             custom.CarParamsSP().as_reader())
    CS = car.CarState(cruiseState={"enabled": True, "available": True}, vEgo=30 * MPH, aEgo=-2.0).as_reader()
    self.assertEqual([n for _ in range(300) for n in ev.update(CS, Events(), hands_on_level=2, cancel=True).names], [])


class TestStockHandsOn(OpenpilotTestCase):
  def make(self, **kw):
    return CarSpecificEventsSP(structs.CarParams(brand="honda", pcmCruise=True, **kw).as_reader(), custom.CarParamsSP().as_reader())

  @parameterized.expand([(0, True, None), (1, True, "stockHandsOn"), (2, True, "stockHandsOnFinal"), (1, False, None), (2, False, None)])
  def test_warns_only_while_it_can_cancel_cruise(self, level, cruise, expected):
    CS = car.CarState(cruiseState={"enabled": cruise, "available": True}, vEgo=60 * MPH)
    self.assertEqual(self.make().update(CS.as_reader(), Events(), level).names, [getattr(EventNameSP, expected)] if expected else [])

  def test_silent_when_openpilot_runs_the_speed(self):
    CS = car.CarState(cruiseState={"enabled": True, "available": True}, vEgo=60 * MPH)
    self.assertEqual(self.make(openpilotLongitudinalControl=True).update(CS.as_reader(), Events(), 2).names, [])

  def press_set(self, mph, level=0, on_after=None, button="decelCruise", **kw):
    ev, names = self.make(), []
    for i in range(200):
      events = [{"type": button, "pressed": i == 20}] if i in (20, 36) else []
      on = on_after is not None and i >= 36 + on_after
      CS = car.CarState(cruiseState={"enabled": on, "available": True}, vEgo=mph * MPH, buttonEvents=events, **kw)
      names += ev.update(CS.as_reader(), Events(), level if i < 40 else 0).names
    return names

  def test_says_why_set_did_nothing(self):
    for button in ("decelCruise", "accelCruise"):
      self.assertEqual(self.press_set(50, level=2, button=button), [EventNameSP.stockCruiseRefusedHandsOn])
      self.assertEqual(self.press_set(20, button=button), [EventNameSP.stockCruiseRefusedSpeed])

  def test_quiet_when_set_worked_or_the_reason_is_unknown(self):
    self.assertEqual([n for n in self.press_set(50, level=2, on_after=17) if n == EventNameSP.stockCruiseRefusedHandsOn], [])
    self.assertEqual(self.press_set(50), [])
    self.assertEqual(self.press_set(20, brakePressed=True), [])
