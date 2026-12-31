from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Events, ET
from openpilot.sunnypilot.selfdrive.car.car_specific import CarSpecificEventsSP
from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP

SLIPPED = custom.OnroadEventSP.EventName.steeringSlipped
MPH = 0.44704


def drive(ev, mph=58, angle=-9.5, torque=50, lat_active=True, bumps=(100,), frames=200, bump_torque=1200, hold=30):
  """frames where it warns. Each bump jolts the torque sensor and unwinds the wheel, like the one on Dec 30 2026."""
  fired = []
  for i in range(frames):
    since = min((i - b for b in bumps if i >= b), default=None)
    CS = car.CarState(vEgo=mph * MPH, steeringAngleDeg=angle if since is None else angle * .3,
                      steeringTorque=bump_torque if any(-3 <= i - b < 5 for b in bumps) else torque)
    if SLIPPED in ev.update(CS.as_reader(), Events(), steer_cut_out=since is not None and since < hold, lat_active=lat_active).names:
      fired.append(i)
  return fired


class TestSteeringSlipped(OpenpilotTestCase):
  def make(self, **kw):
    return CarSpecificEventsSP(structs.CarParams(**({"brand": "honda", "pcmCruise": True} | kw)).as_reader(), custom.CarParamsSP().as_reader())

  @parameterized.expand([({},), ({"angle": 9.5},), ({"mph": 28},), ({"torque": -217},)])
  def test_warns_right_away(self, kw):
    self.assertEqual(drive(self.make(), **kw), [100])

  @parameterized.expand([
    ("straight", {"angle": 2.6}),
    ("driver holding on", {"torque": 753}),
    ("driver pulling the other way", {"torque": -3000}),
    ("slow", {"mph": 20}),
    ("not steering", {"lat_active": False}),
    ("no bump", {"bumps": ()}),
  ])
  def test_quiet(self, _, kw):
    self.assertEqual(drive(self.make(), **kw), [])

  def test_once_per_bump(self):
    self.assertEqual(drive(self.make(), bumps=(100, 104, 150), hold=2), [100])

  def test_quiet_without_history(self):
    self.assertEqual(drive(self.make(), bumps=(0,)), [])

  def test_works_with_openpilot_longitudinal(self):
    self.assertEqual(drive(self.make(pcmCruise=False, openpilotLongitudinalControl=True)), [100])

  def test_other_brands_stay_quiet(self):
    self.assertEqual(drive(self.make(brand="toyota")), [])

  def test_alert_is_a_warning(self):
    alert = EVENTS_SP[SLIPPED][ET.PERMANENT]
    self.assertEqual(alert.alert_status, log.SelfdriveState.AlertStatus.userPrompt)
    self.assertEqual(alert.visual_alert, car.CarControl.HUDControl.VisualAlert.steerRequired)
