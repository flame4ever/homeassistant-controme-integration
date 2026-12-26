# Changelog

## Unreleased

### New Features
- **Additional return sensors** (#54): the new option "Additional return sensors" gives sensors a return temperature entity although their Controme description does not name the return flow. The choice is stored by sensor ID; nothing changes until a sensor is selected.

### Changes
- **Return sensors recognized by more descriptions** (#54): "rl" in any case as a separate word (e.g. "bathroom_rl") and the plural "Rückläufe" are recognized too. Sensors with such a description that were skipped before get a new return temperature entity after the update; existing entities stay as they are.

## 2.9.0 (2026-12-21)

### New Features
- **Hide rooms and floors in the panel** (#50): the new options "Rooms the panel does not show" and "Floors the panel does not show" leave rooms or whole floors out of the Übersicht, Details and Verlauf. Entities, their data and what the panel may change stay as they are. A hidden floor also hides rooms that are added to it later.
- **Panel without a sidebar entry** (#51): with the new option "Show Controme in the sidebar" switched off, the panel has no entry in the sidebar of Home Assistant and stays reachable at `/controme-dashboard`, for example from a link in your own dashboard.

### Fixes
- **Long scene lists** (#47): the scene list is read with a timeout of 30 seconds instead of 5 and in the background. Systems with many scenes, where Controme needs more than 5 seconds for the list, get their scenes again, and neither the start nor the regular update waits for the list. `controme.activate_scene` waits up to 30 seconds for the list too.

### Notes
- Nothing is hidden and the sidebar entry is shown by default, so the panel looks the same after the update.
- With several Controme systems there is still one panel: it is in the sidebar as long as one of them has "Show Controme in the sidebar" switched on.
- A hidden room is not offered in the schedule dialog as a room to copy to or from. Until the panel knows which rooms are hidden it shows "Daten werden geladen" instead of the rooms.
- Right after a start the attribute `scenes` and the scene sensor can be empty for a few seconds, until the list is there.
- The demo GIFs in the README are unchanged, the panel looks the same in this version.
- Workflows: `actions/checkout`, `actions/setup-python` and `actions/setup-node` 7.

## 2.8.1 (2026-12-10)

### Changes
- **History view (panel)**: the player with the play button, the time and the position bar stays at the top while the rooms scroll below it. Title, period slider and legend scroll away as before.

### Notes
- Only the panel changed; entities, services and options are the same as in 2.8.0.
- The demo GIFs in the README show the new behaviour.

## 2.8.0 (2026-12-10)

### New Features
- **Temporary targets on the thermostat** (#37): the new option "Setting the temperature on the thermostat" lets `climate.set_temperature` set a temporary target (Controme `ziel`) instead of the permanent one (`soll`), with an optional duration. The scenes and heating programs of Controme then stay as they are. The default is unchanged (permanent).
- **`controme.set_permanent_temperature`**: sets the permanent target whatever the option says. The weekly schedule and "keep" in the panel always set the permanent target.
- **Valve open** (#33): a binary sensor per room with outputs (`binary_sensor.controme_<room>_valve_open`), on while an output is above 0.
- **Relay outputs** (#33): with the new option "Relay outputs (on/off)" the valve position, the output sensors and the valve bars of the panel show 0 % and 100 % instead of 0 % and 1 %. Off by default, because the API does not report the hardware.

### Fixes
- **Return sensors with newer firmware** (#38): sensors described as "Hülsenfühler <room>" are created as return sensors again. "Ruecklauf" without umlaut is recognized too.
- **Home Assistant 2026.11 and newer** (#39): the climate entity uses the new temperature attributes (`native_...`), the deprecation warnings in the log are gone. Older Home Assistant versions keep working.

### Changes
- **Operation mode as a number (changed behaviour)**: 0 now means cooling and 1 off (2 = heating, 3 = on), following the IP-Symcon module; before, 0 was read as off and 1 as cooling. This only affects firmware that reports the operation mode as a number; there the HVAC mode of the climate entity changes between off and cool, so check automations that use it. Controme does not document the numbers and the question in #22 stayed unanswered, so please report if your system shows the wrong mode.

### Notes
- After the update every room with outputs gets one new entity "Valve open". Saving the options reloads the integration.
- Sleeve sensors whose description also names "Vorlauf", a temperature or a humidity are not treated as return sensors.
- The demo GIFs in the README are unchanged, the panel looks the same in this version.

## 2.7.0 (2026-12-10)

### New Features
- **Minimize or maximize all** (panel): The Übersicht gets the buttons "Alle maximieren" and "Alle minimieren". They open every room card or reduce it to its header, and open the floors so the change is seen.

### Changes
- "Alle aufklappen" and "Alle einklappen" now only open or close the floors and leave the cards as they are. In 2.6.0 they also opened or closed every card in the Übersicht; that is the job of the new buttons.

### Notes
- The demo in the README (light and dark) shows the new buttons and a weekly schedule with a night setback (19 °C from 20:00, 23 °C from 05:00). The offline preview `tests/panel_preview.html` now shows the real next switching point after saving a schedule.

## 2.6.0 (2026-12-09)

### New Features
- **Expand or collapse all** (panel): Übersicht and Details get the buttons "Alle aufklappen" and "Alle einklappen". They open or close every floor at once, in the Übersicht also every room card. The buttons per floor and per card stay.

### Notes
- The demo in the README shows a mouse pointer and the new buttons. It exists in a light and a dark version (`docs/panel-demo.gif`, `docs/panel-demo-dark.gif`); the README shows the one that fits the color scheme of the reader.

## 2.5.1 (2026-12-09)

### Fixes
- **Setup form**: After an error (system not reachable, invalid house ID) the form keeps the address, the user and the house ID that were entered; only the password has to be typed again.
- **Removal**: Removing the integration entry deletes its stored weekly schedules. Before, the file `controme.schedules.<entry>` stayed in the storage of Home Assistant.

## 2.5.0 (2026-12-09)

### New Features
- **Dashboard Panel**: New panel "Controme" in the sidebar (`/controme-dashboard`, for all users) with the views Übersicht, Details and Verlauf, light and dark, from 375 px width. The house icon in the header leads back to the default dashboard, and the menu button also appears when the Home Assistant sidebar is always hidden. A single JavaScript file without dependencies or external requests.
- **Own design** (panel): The panel takes colors and font from the Home Assistant theme, has one header with the views instead of its own sidebar, and a simpler room card (name, target, current temperature, opened: boost slider and schedule). The URL parts of the views are now `uebersicht`, `details` and `verlauf`; the old ones still open their view.
- **Period of the Verlauf** (panel): A slider "Zeitraum" sets the played period to 3, 6, 12 or 24 hours or 2, 3, 5, 7 or 10 days; the choice is stored per browser. From 5 days on the view uses steps of an hour.
- **All sensors enabled**: Valve position, output and further room sensors are no longer disabled by default. Existing ones that the integration had disabled are enabled at the next start if their room, output or sensor still exists (Home Assistant reloads the integration once afterwards); sensors disabled by the user stay disabled.
- **Found in the network**: Home Assistant offers a Controme mini server it sees in the network (DHCP, host name containing `contromeminiserver`); if the server gets a new IP address, the address of its entry is updated.
- **Reconfigure and reauthentication**: The address, username and password of an entry can be changed under "Reconfigure". If Controme refuses a change because of the credentials, Home Assistant asks for them again.
- **New rooms without a reload**: Rooms, outputs and sensors that are added in Controme appear with the next update. The device of a room that Controme no longer reports can be deleted on its device page.
- **Diagnostics**: "Download diagnostics" of the entry contains the configuration and the last data read from Controme, without the address, username and password.
- **Controme logo** (panel): The header of the panel shows the Controme logo, a file of the integration itself.
- **All rooms released** (panel): Without a choice in the options every room can be changed from the panel, also rooms added later. A list saved before stays as it is, also an empty one from saving the options without choosing rooms: select all rooms in the options to get the default. An empty list locks every room.
- **Room names** (panel): The panel shows the room names from Controme; a device renamed in Home Assistant keeps its Controme name in the panel.
- **Temporary raise from the panel**: For released rooms the slider raises the target temporarily (up to +5 K, at most 30 °C, 30 minutes to 3 hours). Releasing the slider only opens a confirmation, only "Bestätigen" sends.
- **Temporary state in the panel**: On firmwares that report `temporary_mode`, `temporary_until` and `permanent_target_temperature` the card shows "Danach: 21,0° um 17:30" and a raise starts from the permanent target. The tested firmware does not report them.
- **Running raise in the panel**: The integration remembers a raise with a duration (`raise_until`, `raise_previous_target`, not recorded, kept across a restart). The card shows the estimated remaining time and offers to end it, to change its duration and "Dauerhaft übernehmen", each with a confirmation, through the new commands `controme/panel/reset_temporary_temperature` and `controme/panel/keep_temporary_temperature` with the checks of the allowlist. `controme.reset_temporary_temperature` now also works for such a raise on firmwares without `perm_solltemperatur`.
- **Weekly schedule** (panel): Released rooms get "Zeitprogramm" with an editor for one week of switching points (up to 12 per day, copy a day to Mon-Fri, Sat-Sun or all days). The integration stores them in Home Assistant and sets the target temperature permanently at every due switching point, only for rooms on the allowlist. During a running temporary value a switching point becomes the value to return to (`schedule_return_target`): ✕ sends it, and it is set when the temporary value ends by itself. New commands `controme/panel/schedules` and `controme/panel/save_schedule`, new attributes `schedule_enabled`, `schedule_next`, `schedule_next_temperature` (not recorded). Missed switching points are not caught up. The editor can take the switching points of another room and, on saving, push the week to other released rooms. Saving a schedule sends nothing; the first change happens at the next switching point.
- **Rückblick**: The room name in Details and in the Verlauf opens the last 48 hours of the room with current temperature, target and valve opening.
- **Colors in the Verlauf**: A card is orange while a valve is open and tinted in the accent color while the valves are closed and the room is cooling down.
- **Output sensors**: One sensor per room output (`sensor.controme_<room>_output_<key>`), used for the valve history of the history view.
- **Climate attributes**: `floor_id`, `floor_index`, `floor_name`, `room_id`, `room_icon` (from `/rooms/`, at most every 10 minutes) and `outputs`, all excluded from the recorder.

### Notes
- The password fields of the setup are masked, the setup step explains the two ways to find the system, and the errors of an update are translated.
- The icons of the valve, output and hub sensors come from `icons.json` now, so the state attribute `icon` of the valve and output sensors is gone; their icon shown is the same. The hub sensors (last transmission, stale sensors, scenes) and the operation mode get an icon for the first time.
- `frontend` and `panel_custom` are dependencies of the integration now (they were needed before, too).
- The README named the MIT license by mistake; the project is and was under the GPL v3 (see `LICENSE`).
- `quality_scale.yaml` documents where the integration stands against the Home Assistant quality scale.
- The allowlist of the panel **only protects the write path of the panel**. It does not protect against `climate.set_temperature`, `controme.*` services, automations, the developer tools or other cards, and it is no user permission system.
- Writing only happens through the new WebSocket command, which checks the registry entry, the loaded config entry, the allowlist and that the room is available on the server and then calls `controme.set_temporary_temperature` for exactly one entity. The allowlist stores entity registry IDs; read-only users get "Unauthorized".
- Elements without data are left out: no values of the Controme heating programs, weather, scenes or calendar. On relay systems the outputs are only 0/1.
- Existing entity IDs, unique IDs and state values are unchanged, the snapshot test of the IDs still passes. The exceptions are named above: the state attribute `icon` of the valve and output sensors is gone, and sensors that were disabled by default are enabled.

### Under the Hood
- Manifest: dependencies `frontend`, `http`, `panel_custom` and `websocket_api`, DHCP matcher for the mini server. Cache busting of the panel via the hash of the panel file.
- Tests with the Home Assistant test harness in `tests/ha` (`pytest`, 569 tests, 99 % line coverage, config flow 100 %), run by the workflow `tests.yml` together with the offline tests.
- Offline tests: Python for the attributes, output sensors, write command and registration; `tests/frontend/panel.test.mjs` (`node --test`) for the panel logic; `tests/panel_preview.html` as an offline preview with a mock Home Assistant.

## 2.4.0 (2026-11-01)

### New Features
- **Control Deviation** (#3): New room sensor `sensor.controme_<room>_control_deviation` in K: current temperature minus target temperature plus total offset, rounded to 0.01 K (negative = too cold). Calculated from the room data without an extra request, enabled by default, with the device class for temperature differences (`temperature_delta`), so the value is converted as a difference and not like an absolute temperature.
- **Valve Position** (#3): New room sensor `sensor.controme_<room>_valve` (%, disabled by default) with the mean of the room's outputs from `/outs/` and the single outputs in the attribute `outputs` (keys without the spaces Controme sometimes sends). Only for rooms with outputs. On relay systems the values are only 0/1.
- **Further Room Sensors** (#3): Sensors of a room that are neither the room temperature sensor nor a return sensor get their own entity (`sensor.controme_<room>_sensor_<name>`, disabled by default, named after the Controme description, attributes `sensor_id` and `last_transmission`), but only if the description clearly names humidity or temperature; everything else is skipped and logged at debug level. They often only duplicate the room humidity (e.g. "LuftFeuchte" sensors), hence disabled by default.
- **Reset Temporary Temperature** (#3): New service `controme.reset_temporary_temperature` for Controme climate entities. It sends the permanent target temperature that Controme reports for the room (`perm_solltemperatur`) as normal target temperature, which ends the temporary value. Without a reported permanent target temperature nothing is sent and a translated error is shown (the tested firmware does not report it); if Controme reports that no temporary temperature is active, nothing is sent.
- **Scene List** (#4): New diagnostic hub sensor `sensor.controme_scenes` with the number of scenes and the attribute `scenes` (ID, name and rooms of every scene). Climate entities get the attribute `scenes` with exactly the scenes `controme.activate_scene` accepts for the room. The scene list is read during setup, at most every 10 minutes and after a scene was activated; errors keep the last list. Both attributes are excluded from the recorder.
- **Hub Device Information** (#3): If the firmware reports software date, branch and hardware via `/info/`, they are shown as software and hardware version of the hub device. The request is made once during setup without credentials and with a 5 second timeout; an empty answer or an error changes nothing.

### Notes
- The duration of a scene is not reliable on the tested firmware (a 2-minute scene was still active after 3.5 minutes); the README says so now.
- The attributes `outputs` (valve position) and `last_transmission` (further room sensors) are excluded from the recorder, they change with almost every update.
- Heating programs cannot be switched and CPU load, temperature and uptime of the Controme system cannot be shown, because the API offers no calls for them.
- The total offset keeps the unit °C on purpose; changing it would break the long-term statistics.
- Thanks to ldoench for PR #24 (hub device link via `via_device_id`). The same change was already part of 2.0.0, so the PR was closed without merging.

### Under the Hood
- Purely additive: existing entity IDs, unique IDs and values are unchanged. A snapshot test compares all IDs with those of 2.3.0 (`tests/fixtures/entity_ids_2.3.0.json`).
- The reset service uses the existing single-room write guard; offline tests count that exactly one request is sent with a permanent target temperature and none without.
- New offline tests for the read features (`tests/test_read_features.py`): formulas with live examples, output and sensor classification, `/info/` errors, scene throttling and errors, translation keys of en and de.

## 2.3.0 (2026-10-31)

### New Features
- **Scenes** (#4): New service `controme.activate_scene` on the Controme climate entities (scene ID, optional approximate duration 1-1440 minutes). For safety only scenes that contain exactly the room of the selected entity are activated: the scene list is read first, the listed room is matched by its name "Floor / Room", and scenes for several rooms (e.g. "*"), unknown scenes, other rooms or ambiguous room names are refused with a translated error before anything is sent. The request always contains the room ID, but Controme applies a scene to all rooms it lists regardless of the room ID, so the protection of other rooms relies only on this check; if Controme reports that other rooms were affected, an error and a warning with the room names follow. There are no scene entities.

### Under the Hood
- The single-room write guard also accepts scene writes, but only with a numeric scene ID and a purely numeric `room_id`; paths are matched exactly (no trailing characters).
- The refresh after a scene is delayed like after a temporary temperature.
- Offline tests with a counting mock show that no request is sent for refused scenes.
- Existing entity IDs, unique IDs and values are unchanged.

## 2.2.0 (2026-10-31)

### New Features
- **Temporary Temperature** (#3): New service `controme.set_temporary_temperature` for Controme climate entities (temperature 5-30 °C in steps of 0.5, optional duration 1-1440 minutes, otherwise the Controme default duration). The new value is shown right away and confirmed by a refresh about 10 seconds later. The duration is only approximate, a normal `climate.set_temperature` ends the temporary value, and the API reports no status of the temporary mode (the attributes `temporary_mode`, `temporary_until` and `permanent_target_temperature` only appear if a firmware reports these documented fields).

### Changes
- **Errors**: All errors are translated (English and German), including wrong credentials ("Authentication failed"), failed writes and the rejected HVAC mode change.
- **Config Flow**: The fields API URL, username and password have descriptions; the password description says that the credentials are only checked when something is written.
- **Documentation**: README section on removing the integration.
- **Brand**: The integration ships its own `brand/` folder (icon and logo, the same files as in the home-assistant/brands repository), as now expected by HACS and preferred by Home Assistant 2026.3 and newer.
- The HVAC mode stays read only as in 2.1.0. Existing entity IDs, unique IDs and values are unchanged.

### Not Included (removed after the live test)
- **Switching the HVAC mode** (#4, #22): The tested firmware rejects the documented call `POST /rooms/{room}/` with `action=betriebsart` (HTTP 400 "please check the url"). The feature was removed completely; it will only come back with a confirmed working API call.
- **Activating scenes** (#4): After a scene call with `room_id`, Controme answered with the list of all rooms, so it apparently does not reliably apply the scene to a single room. Because a scene for all rooms is too risky, the service was removed completely.

### Under the Hood
- Central write helper for set_temperature and the temporary temperature with form encoding, timeout and error mapping. It only sends writes for exactly one room (checked relative to the configured base URL, so URLs with a path prefix work) and refuses everything else with a translated error before sending. Credentials are never logged.
- The service is registered in `async_setup` and checks that the config entry is loaded; `services.yaml` with selectors and translations.
- Offline tests for URLs, request bodies, the single-room guard (with and without path prefix), error mapping, the delayed refresh and service limits (`tests/test_write_actions.py`).

## 2.1.0 (2026-10-30)

### New Features
- **Transmission Monitoring** (#21): The Controme hub device gets three diagnostic entities: "Last transmission" (newest transmission of all sensors), "Stale sensors" (number of sensors without a transmission within the threshold) and the problem binary sensor "Transmission problem" with the attributes `threshold_minutes` and `stale_sensors` (up to 20 sensors, oldest first). The values are recalculated every minute, so the flag also turns on while the Controme system cannot be reached. The entity IDs are fixed and language independent: `sensor.controme_last_transmission`, `sensor.controme_stale_sensors` and `binary_sensor.controme_transmission_problem`.
- **Options**: The threshold for stale sensors can be set under Configure (5-1440 minutes, default 15). Existing entries use the default; stored values below 5 are treated as 5, so the flag does not flicker because of the minute resolution of Controme.

### Notes
- **Room Temperature Sensor** (#5): No change needed. The current temperature of a room already is the value of the sensor that Controme marks as room temperature sensor (also for virtual sensors); this was checked on a live system for all rooms.
- Controme reports local time without a time zone; the Home Assistant time zone must match the Controme system (see README). The behavior in the repeated and the skipped hour of the daylight saving time change is covered by offline tests (`tests/test_transmission.py`, need the tz database, e.g. the `tzdata` package on Windows, otherwise they are skipped).
- Purely additive: existing entities, entity IDs, unique IDs and values are unchanged.

## 2.0.0 (2026-10-30)

> **Breaking:** Home Assistant 2026.8.0 or newer is required. Entity IDs and unique IDs stay the same, but some display names change and climate entities now show the Controme operation mode and heating activity.

### Bug Fixes
- **Offset Sensors**: Values of 0 and negative values (e.g. total offset) no longer mark the sensor as unavailable
- **Entity IDs**: Room names with umlauts or special characters (e.g. "Küche", "WC & Flur") now produce valid entity IDs (#25)
- **Rooms Without ID**: Fixed a crash during setup when a room has no ID
- **Floor as Room**: Entities created from floors without rooms now receive updates
- **Removed Rooms**: Entities become unavailable when their room disappears from the API data
- **Climate HVAC Mode**: The HVAC mode follows the Controme operation mode (heating, cooling, off) instead of always showing "Heat"; the non-functional "Off" option is gone (#10, #22). Integer values (also as digit strings) are mapped as 0 = off, 1 = cooling, 2 = heating; this mapping comes from issue #22 and is not documented by Controme. Boolean and unknown values fall back to heating.
- **Climate HVAC Action**: Climate entities show whether a room is actively heating or idle, based on the room's outputs from `/outs/` (#10). Malformed `/outs/` data is skipped and never makes the update fail. `/outs/` has its own 5 second timeout, the main update keeps 10 seconds.
- **Return Sensors Not Found**: Return sensors described as "... RL" or "Return ..." are detected, not only "Rücklauf" (#5, #13)
- **Haus ID**: The house ID can be entered during setup (default 1) instead of being hard coded (#9). Only digits are accepted, leading zeros are removed ("01" is stored as "1"), and the duplicate check compares the normalized IDs. Existing entries are not migrated.
- **Renaming Entities**: Renaming an entity, assigning an area or enabling/disabling it no longer leaves it without a state (#23)
- **Set Temperature Errors**: Failures (wrong credentials, connection errors) are now shown in the UI, and the request has a timeout
- **Return Sensors**: Return temperatures are reported as numbers
- **Config Flow**: The same Controme system can no longer be added twice; the connection test uses Home Assistant's HTTP session and no longer sends misleading Basic Auth
- **Availability**: Entities now really become unavailable when their room disappears or a value is missing or not numeric. Before, the coordinator entity ignored this and only reflected the last update.
- **Config Flow Errors**: Errors are shown on the step where they occurred (credentials, system selection, manual entry) instead of the system selection step
- **Set Temperature on Floors**: Floors without rooms and rooms without their own ID now reject setting a temperature with a clear error instead of sending it to a wrong room ID
- **Coordinator**: Responses without JSON content type are parsed; connection errors are reported once by the coordinator instead of being logged twice

### Changes
- **Entity Names**: Sensor names now come from the translations instead of hard coded German texts. English installations show English names. Return temperature sensors include their sensor name, so several return sensors in one room can be told apart. Climate entities take the name of their room device. Entity IDs and unique IDs are unchanged.
- **Config Flow**: All steps (user, manual entry, credentials, system selection) and the discovery method options are translated in English and German. The descriptions point out that credentials are only checked when a temperature is set.
- **Return Sensors**: Return temperature sensors are named after their Controme description (e.g. "Rücklauf 1 Wohnraum") instead of the hardware ID
- **Device Model**: Room devices consistently use the model "Room"
- **Operation Mode**: Removed state translations that never matched the values reported by Controme ("Heating")
- **Requirements**: Home Assistant 2026.8.0 or newer is required (via_device_id for devices)
- **Documentation**: README lists the limitation that several Controme systems with the same haus_id are not supported

### Under the Hood
- Coordinator stored in `entry.runtime_data` instead of `hass.data`; config entry passed to the coordinator
- Room devices link to the hub device via `via_device_id` (the `via_device` tuple is deprecated in Home Assistant 2026.8)
- `asyncio.timeout` instead of `async_timeout`, `ConfigFlowResult` instead of `FlowResult`
- `PARALLEL_UPDATES` set for sensors (0) and climate (1)
- Removed dead code (unused house selection step, progress step handler, hub device info), unused imports and the wrong `loggers` entry in the manifest

## 1.1.2 (2025-03-19)

### Enhancements
- **Improved API Efficiency**: Removed redundant API calls by optimizing the data update process through the coordinator
- **Immediate Updates**: Climate entities now trigger an immediate data refresh after temperature changes for consistent state across all entities
- **Better Logging**: Added detailed data logging in the coordinator for improved debugging capabilities

### Bug Fixes
- **Error Handling**: Fixed error "could not convert string to float" for non-numeric sensor values like "kein Sensor vorhanden"
- **Sensor Availability**: Non-numeric values for temperature/humidity sensors now correctly mark the entity as unavailable instead of failing
- **Mode Sensor Improvements**: Made the operation mode sensor more robust with better data handling

### Under the Hood
- **Code Optimization**: Streamlined the entity update process to minimize server requests
- **Better Error Reporting**: More detailed error information in logs
- **Coordinator Improvements**: Enhanced the DataUpdateCoordinator with better timing metrics 