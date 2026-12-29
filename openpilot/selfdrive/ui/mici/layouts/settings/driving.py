from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigParamControl, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants


class DrivingLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._personality_toggle = BigMultiParamToggle("driving personality", "LongitudinalPersonality", ["aggressive", "standard", "relaxed"],
                                                   description="Standard is recommended.\n" +
                                                               "Aggressive follows closer, with firmer gas and braking.\n" +
                                                               "Relaxed follows at the same distance as Standard, with gentler acceleration.\n" +
                                                               "Use the steering wheel distance button on supported cars.")
    self._initial_cruise_speed = InitialCruiseSpeedButton()
    self._initial_cruise_speed.set_visible(lambda: ui_state.CP is not None and ui_state.has_longitudinal_control and not ui_state.CP.pcmCruise)
    ldw_toggle = BigParamControl("lane departure warnings", "IsLdwEnabled",
                                 description="Warn when you drift across a detected lane line.\n" +
                                             "Only above 31 mph (50 km/h), with no turn signal.")
    always_on_dm_toggle = BigParamControl("always-on driver monitor", "AlwaysOnDM", description="Monitor the driver even when sunnypilot is not engaged.")
    enable_openpilot = BigParamControl("enable sunnypilot", "OpenpilotEnabledToggle", toggle_callback=restart_needed_callback,
                                       description="Enable to use sunnypilot driver assistance.\n" +
                                                   "Disable to use your car's stock driver assistance.")

    # Honda's ACC keeps the gas, brakes and emergency braking. These only press the cruise buttons.
    self._button_cruise = BigParamControl("adjust cruise speed", "IntelligentCruiseButtonManagement", toggle_callback=restart_needed_callback,
                                          description="Lets sunnypilot press your cruise buttons (alpha).\n" +
                                                      "Your car's own cruise and emergency braking stay on.\n" +
                                                      "Does nothing until you also turn on model picks speed.")
    self._model_speed = BigParamControl("model picks speed", "SmartCruiseControlVision",
                                        description="The driving model lowers your set speed for curves and traffic, never above what you set.\n" +
                                                    "It can't stop the car. You brake for lights and signs.")
    self._button_cruise.set_visible(self._button_cruise_available)
    self._model_speed.set_visible(lambda: self._button_cruise_available() and self._button_cruise._checked)
    self._button_cruise.set_enabled(lambda: not ui_state.engaged)
    self._model_speed.set_enabled(lambda: not ui_state.engaged)

    self._scroller.add_widgets([
      self._personality_toggle,
      self._initial_cruise_speed,
      self._button_cruise,
      self._model_speed,
      always_on_dm_toggle,
      ldw_toggle,
      enable_openpilot,
    ])

    # Toggle lists
    self._refresh_toggles = (
      ("IntelligentCruiseButtonManagement", self._button_cruise),
      ("SmartCruiseControlVision", self._model_speed),
      ("IsLdwEnabled", ldw_toggle),
      ("AlwaysOnDM", always_on_dm_toggle),
      ("OpenpilotEnabledToggle", enable_openpilot),
    )

    enable_openpilot.set_enabled(lambda: not ui_state.engaged)
    always_on_dm_toggle.set_enabled(not ui_state.params.get_bool("AlwaysOnDMLock"))

    if ui_state.params.get_bool("ShowDebugInfo"):
      gui_app.set_show_touches(True)
      gui_app.set_show_fps(True)

    ui_state.add_engaged_transition_callback(self._update_toggles)

  @staticmethod
  def _button_cruise_available() -> bool:
    return ui_state.CP_SP is not None and ui_state.CP_SP.intelligentCruiseButtonManagementAvailable and not ui_state.has_longitudinal_control

  def _update_state(self):
    super()._update_state()

    if ui_state.sm.updated["selfdriveState"]:
      personality = PERSONALITY_TO_INT[ui_state.sm["selfdriveState"].personality]
      if personality != ui_state.personality and ui_state.started:
        self._personality_toggle.set_value(self._personality_toggle._options[personality])
      ui_state.personality = personality

  def show_event(self):
    super().show_event()
    self._update_toggles()

  def _update_toggles(self):
    ui_state.update_params()
    self._initial_cruise_speed.refresh()

    if ui_state.CP is not None:
      self._personality_toggle.set_visible(ui_state.has_longitudinal_control)

    # Refresh toggles from params to mirror external changes
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
