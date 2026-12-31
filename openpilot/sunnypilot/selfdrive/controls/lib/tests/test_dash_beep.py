from openpilot.cereal import custom, log
from opendbc.car.structs import car
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.selfdrive.controls.lib.dash_beep import DashBeep, ONCE_FRAMES
from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP

Sound = log.SelfdriveState.AudibleAlert
Status = log.SelfdriveState.AlertStatus
Visual = car.CarControl.HUDControl.VisualAlert


class TestDashBeep(OpenpilotTestCase):
  def beeps(self, sound, visual=Visual.none, status=Status.userPrompt, frames=500):
    d = DashBeep()
    d.update("", Sound.none, Status.normal, Visual.none)
    return sum(d.update("a", sound, status, visual) for _ in range(frames))

  @parameterized.expand([(Sound.promptRepeat,), (Sound.promptDistracted,), (Sound.warningSoft,), (Sound.warningImmediateSystem,),
                         (Sound.warningImmediateUser,)])
  def test_repeating_warnings_beep_until_they_clear(self, sound):
    self.assertEqual(self.beeps(sound), 500)

  def test_single_warnings_beep_once(self):
    self.assertEqual(self.beeps(Sound.prompt), ONCE_FRAMES)

  @parameterized.expand([(Sound.none,), (Sound.engage,), (Sound.disengage,), (Sound.refuse,), (Sound.preAlert,), (Sound.complete,), (25,)])
  def test_other_sounds_stay_on_the_comma(self, sound):
    self.assertEqual(self.beeps(sound), 0)

  def test_no_beep_for_lane_departure(self):
    self.assertEqual(self.beeps(Sound.prompt, Visual.ldw), 0)

  def test_no_beep_for_chimes_that_sound_like_warnings(self):
    chime = EVENTS_SP[custom.OnroadEventSP.EventName.e2eChime][ET.PERMANENT]
    self.assertEqual(chime.audible_alert, Sound.prompt)
    self.assertEqual(self.beeps(chime.audible_alert, chime.visual_alert, chime.alert_status), 0)

  def test_a_new_warning_beeps_again(self):
    d = DashBeep()
    for alert in ("a", "b", "", "b"):
      sound = Sound.prompt if alert else Sound.none
      self.assertEqual(sum(d.update(alert, sound, Status.userPrompt, Visual.none) for _ in range(300)), ONCE_FRAMES if alert else 0)
