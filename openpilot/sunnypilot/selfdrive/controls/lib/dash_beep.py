"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.common.realtime import DT_CTRL

AlertStatus = log.SelfdriveState.AlertStatus
AudibleAlert = log.SelfdriveState.AudibleAlert
VisualAlert = car.CarControl.HUDControl.VisualAlert

ONCE_FRAMES = int(1. / DT_CTRL)

WARN_ONCE = (AudibleAlert.prompt, )
WARN_REPEAT = (AudibleAlert.promptRepeat, AudibleAlert.promptDistracted, AudibleAlert.warningSoft,
               AudibleAlert.warningImmediateSystem, AudibleAlert.warningImmediateUser)


class DashBeep:
  """Have the car beep along with our warnings. Not for engage, disengage, chimes or shift beeps."""

  def __init__(self):
    self.alert_type = ""
    self.frames = 0

  def update(self, alert_type: str, sound: int, status: int, visual: int) -> bool:
    self.frames = self.frames + 1 if alert_type == self.alert_type else 0
    self.alert_type = alert_type

    # "Car ahead is moving" and "steering is back" share the sound of real warnings
    if status == AlertStatus.normal:
      return False
    # Lane departure mostly goes off while the driver is steering. The comma's sound is enough.
    if visual == VisualAlert.ldw:
      return False
    return sound in WARN_REPEAT or (sound in WARN_ONCE and self.frames < ONCE_FRAMES)
