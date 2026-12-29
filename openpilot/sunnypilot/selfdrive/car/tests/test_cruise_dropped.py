from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import CarSpecificEventsSP

ButtonType = car.CarState.ButtonEvent.Type
DROPPED = custom.OnroadEventSP.EventName.stockCruiseDropped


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
