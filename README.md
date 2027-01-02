# Controme Integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release][releases-shield]][releases]
[![License][license-shield]](LICENSE)

![Integration Example](https://github.com/flame4ever/homeassistant-controme-integration/blob/main/Example.png)

Home Assistant integration for Controme heating systems. [Controme](https://www.controme.com) Smart-Heat-OS is a single-room control for underfloor heating and radiators: a mini server in your network reads the room sensors and drives the valves of the heating circuits. This integration reads that server over its local HTTP API and lets you control and monitor every room in Home Assistant, without any cloud.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/flame4ever/homeassistant-controme-integration/main/docs/panel-demo-dark.gif">
  <img src="https://raw.githubusercontent.com/flame4ever/homeassistant-controme-integration/main/docs/panel-demo.gif" alt="Dashboard panel: overview, minimize and collapse all, temporary raise, weekly schedule, details and history">
</picture>

The animation shows the bundled dashboard panel with made-up rooms and values. It comes in a light and a dark version; which one you see follows your color scheme (the theme set on GitHub, or the one of your browser).

## Use cases

- **See every room at a glance:** current and target temperature, humidity, valve opening and whether a room is heating, in the bundled panel or on your own dashboards.
- **Warm up a room for a while:** raise a bathroom for 2 hours from the panel or with an action, without changing its permanent target.
- **Heat by schedule or presence:** a weekly schedule per room in the panel, or your own automations with `climate.set_temperature` (e.g. lower the target when a window opens or nobody is home).
- **Find out why a room stays cold:** the history view plays back temperatures and valve openings of the whole house for up to 10 days, the control deviation sensor shows how far a room is from its target.
- **Notice dead sensors:** the transmission monitoring flags room sensors that stopped sending, e.g. because of an empty battery.

## Features

- Temperature control for each room
- Current temperature monitoring
- Humidity monitoring
- Return temperature sensors
- Total offset display
- Control deviation (current minus target temperature plus total offset)
- Valve position from the room outputs
- Further humidity and temperature sensors of a room
- Operation mode status
- Transmission monitoring: shows when Controme last received sensor data and flags sensors that stopped transmitting
- List of the Controme temperature scenes
- Services for temporary temperatures, resetting them and single-room scenes
- Dashboard panel with room cards, a detail view and a history view of up to 10 days (see "Dashboard Panel")
- Weekly schedule per room (the integration's own, set from the panel, runs while Home Assistant runs)
- Discovery of the mini server on the network, reconfiguration and re-authentication without removing the integration
- Diagnostics download with redacted address and credentials
- Automatic updates every 60 seconds

## Installation

### HACS (Recommended)
1. Add this repository to HACS as a custom repository
2. Install the "Controme" integration
3. Restart Home Assistant

### Manual Installation
1. Copy the `custom_components/controme` folder to your Home Assistant's `custom_components` directory
2. Restart Home Assistant

## Configuration

1. Go to Settings -> Devices & Services
2. Click "Add Integration"
3. Search for "Controme"
4. Choose whether the integration should search your network for the Controme system or whether you enter it manually
5. Enter your Controme API details:
   - **API URL**: address of the Controme mini server, e.g. `http://192.168.1.100` (`http://` is added if missing). Not asked if the system was found automatically.
   - **Username** and **Password**: a Controme user that may change temperatures. The password is shown masked.
   - **House ID**: the number of the house in Controme, usually `1` (sometimes `2`). Only digits. It becomes part of all entity IDs and cannot be changed later.

**Found automatically:** Home Assistant offers a Controme mini server it sees in the network (DHCP, host name containing `contromeminiserver`) under Settings -> Devices & Services -> Discovered. If the server later gets another IP address, the address of the existing entry is updated (only for an entry set up with an IP address; with several houses on one server only for one of them). Servers with another host name, and a second server next to one that was set up by its host name, are found by the search in step 4 or entered manually.

**Changing the connection later:** Settings -> Devices & Services -> Controme -> menu of the entry (three dots) -> "Reconfigure" changes the address, username and password without removing anything. The house ID stays.

**Wrong credentials:** if Controme refuses a change because of the username or password, Home Assistant asks for them again ("Reauthentication required" under Settings -> Devices & Services).

**Note on credentials:** During setup the integration only checks that the Controme system is reachable (the read API needs no login). Username and password are only checked when a target temperature is set. If they are wrong, setting a temperature fails with an authentication error.

### Options
Settings -> Devices & Services -> Controme -> Configure. Saving reloads the integration.
- **Stale sensor threshold:** see "Transmission Monitoring".
- **Rooms the panel may change:** see "Which rooms the panel may change".
- **Rooms the panel does not show** and **Floors the panel does not show:** see "Hiding rooms and floors".
- **Show Controme in the sidebar:** on by default. Switched off, the panel has no entry in the sidebar of Home Assistant and stays reachable at `/controme-dashboard`, for example from a link in your own dashboard. With several Controme systems there is one panel; it is in the sidebar as long as one of them has this switched on.
- **Setting the temperature on the thermostat:** what `climate.set_temperature` (thermostat card, automations, voice assistants) sets.
  - *Permanent* (default): the target of the active Controme temperature scene, as in all earlier versions.
  - *Temporary:* a temporary target that Controme ends by itself. The scenes and heating programs of Controme stay as they are, so a change in Home Assistant no longer overwrites a scene. `controme.reset_temporary_temperature` ends it early, `controme.set_permanent_temperature` still sets the permanent target. The weekly schedule of the panel and "keep" in the panel always set the permanent target.
- **Duration of the temporary target:** minutes a temperature set on the thermostat lasts (1-1440), only used with "Temporary". Left empty, Controme uses its own default duration; the panel can then not show when the value ends.
- **Relay outputs (on/off):** switch this on if your system switches the valves with relays (e.g. Controme Smart with a relay gateway). Controme reports such outputs as 0 and 1; with the option the valve position, the output sensors and the valve bars of the panel show 0 % and 100 %. The integration cannot detect the hardware, so the option is off by default; leave it off for systems that report the valve position in percent.
- **Additional return sensors:** sensors that measure a return flow although their Controme description does not say so. Offered are the sensors Controme reports, as "Floor / Room: description (ID)", except room temperature sensors, humidity sensors and return sensors that are recognized by their description. The choice is stored by sensor ID, so renaming a sensor in Controme does not change it.
  - A selected sensor gets a return temperature entity (°C). If it was a further sensor before, that entity becomes unavailable and keeps its history; the return entity starts without history. Deselecting the sensor reverses this. Entities you no longer need can be deleted in Home Assistant.
  - A selected sensor that Controme does not report at the moment stays selected and is shown with its ID only.

## Removal

1. Go to Settings -> Devices & Services -> Controme, open the menu of the entry (three dots) and choose "Delete". This removes the devices and entities of the integration from Home Assistant, and the weekly schedules stored for this entry.
2. If you installed via HACS: open HACS, select "Controme" and choose "Remove" (or "Uninstall"). With a manual installation, delete the folder `custom_components/controme` instead.
3. Restart Home Assistant.

Nothing is reset on the Controme system: target temperatures and temporary temperatures that were set via Home Assistant stay as they are. Change them in Controme if needed.

## Supported devices

- **Controme Smart-Heat-OS mini server** with the local JSON API (`/get/json/v1/...` and `/set/json/v1/...`), reached over HTTP in the local network. Developed and tested with a Raspberry Pi based mini server; its firmware reports no version through the API, so none can be named here.
- All rooms, floors, room sensors, return sensors and outputs (valves or relays) that this API reports are supported, for underfloor heating and radiators alike.
- **Not supported:** the Controme cloud access (the integration only talks to the server in your network), systems without the JSON API, and everything the API does not offer: heating programs, boiler or heat pump control, weather data, window contacts and switching the operation mode.

## How data is updated

The integration polls the Controme server every 60 seconds (`/temps/` for the rooms and `/outs/` for the outputs), which is as often as the values change in practice. The scene list and the room icons are read at most every 10 minutes; the scene list in the background with a timeout of 30 seconds, because a long list takes a Controme server more than 10 seconds. After a change from Home Assistant the room is read again about 10 seconds later. There is no push from Controme. If the server cannot be reached, the room entities turn unavailable until it answers again; this is logged once when it starts and once when it ends. Rooms, outputs and sensors that are added in Controme appear in Home Assistant with the next update, without a reload.

## Entities Created

For each room, the integration creates:

### Climate Entity
- Controls room temperature
- Shows current and target temperature
- Shows current humidity
- Shows the Controme operation mode as HVAC mode (heat, cool or off); it can only be changed in Controme
- Attribute `scenes`: the scenes that `controme.activate_scene` would accept for this room (`[{id, name}]`, only scenes that contain exactly this room; the default scene "*" never appears). The attribute is missing until the scene list was read once.

### Sensors
- Current Temperature
- Target Temperature
- Humidity
- Return Temperature (if available): sensors whose Controme description names the return flow ("Rücklauf", "Ruecklauf", "Return", "RL"). Also recognized are the plural ("Rückläufe", "Ruecklaeufe"), "rl" in any case as a separate word between "_", "-" or spaces ("bathroom_rl") and, as in newer firmware, the sensor kind ("Hülsenfühler <room>"); not if the description also names "Vorlauf", a temperature or a humidity, such a sensor stays a further sensor
- Total Offset (unit °C as before, although it is a difference; changing the unit would break the long-term statistics)
- Operation Mode
- **Control Deviation** (`sensor.controme_<room>_control_deviation`, unit K, device class temperature difference): current temperature minus target temperature plus total offset, rounded to 0.01 K. Negative means too cold. Calculated from the room data without an extra request; only created for rooms with current and target temperature. A missing total offset counts as 0.
- **Valve Position** (`sensor.controme_<room>_valve`, %): mean of the room's outputs from `/outs/`. The attribute `outputs` lists the single outputs (e.g. `{"6": 0, "7": 25}`). Only created for rooms with outputs. On relay systems the outputs are only 0 or 1; switch on the option "Relay outputs" to get 0 and 100 %.
- **Output** (`sensor.controme_<room>_output_<key>`, %): one sensor per output of the room, for the history in the history view of the dashboard panel.
- **All sensors are enabled:** every sensor is created enabled. Sensors that an earlier version created disabled (valve position, outputs, further sensors) are enabled when the integration starts, as long as their room, output or sensor still exists; Home Assistant then reloads the integration once after about 30 seconds. A sensor you disabled yourself stays disabled. On relay systems the valve and output sensors show 0 or 1 % unless the option "Relay outputs" is on.
- **Further sensors** (`sensor.controme_<room>_sensor_<name>`): sensors of a room that are neither the room temperature sensor nor a return sensor (recognized or selected in the option "Additional return sensors"), named after their Controme description, with the attributes `sensor_id` and `last_transmission`. Only sensors whose description clearly names humidity ("feuchte"/"humid", %) or temperature ("temp", °C) are created; all others are skipped (see the debug log), nothing is guessed. These sensors often only duplicate the existing humidity sensor of the room (e.g. "LuftFeuchte ..." sensors report the same value as the room humidity).

### Binary Sensors
- **Valve open** (`binary_sensor.controme_<room>_valve_open`, device class opening): on while at least one output of the room is above 0, so it works for relay systems (on/off) and for valve positions in percent alike. Only created for rooms with outputs in `/outs/`; unavailable while `/outs/` reports no numeric value.

### Transmission Monitoring (hub device)
The Controme hub device gets three diagnostic entities, based on the "last transmission" time Controme reports for every sensor:
- **Last transmission** (`sensor.controme_last_transmission`, timestamp): the newest transmission of all sensors
- **Stale sensors** (`sensor.controme_stale_sensors`, number): sensors whose last transmission is older than the threshold
- **Transmission problem** (`binary_sensor.controme_transmission_problem`, problem): on if at least one sensor is stale. The attributes `threshold_minutes` and `stale_sensors` list up to 20 stale sensors (oldest first) with room, sensor (its Controme description), name and last transmission (keys `room`, `sensor`, `name`, `last_transmission`).

The values are recalculated every minute, so a sensor keeps aging and the problem flag turns on even while the Controme system cannot be reached. Sensors without a readable timestamp never count as stale.

**Threshold:** Settings -> Devices & Services -> Controme -> Configure. A sensor is stale if it has not transmitted for longer than the threshold (5-1440 minutes, default 15). Controme reports times in whole minutes, so a sensor can be up to 59 seconds older than shown; the minimum of 5 minutes keeps the flag from flickering. Values below 5 that were stored by an earlier version are treated as 5.

**Time zone:** Controme reports local time without a time zone. The integration assumes the Home Assistant time zone, so it must be the same as the time zone of the Controme system, otherwise the times are off by the difference. In the repeated hour of the change from daylight saving time to standard time the timestamps are ambiguous; the first occurrence is used, so sensors can briefly appear one hour older. Times in the skipped hour of the change to daylight saving time (e.g. 02:30) are read as one hour later (03:30).

### Temperature Scenes (hub device)
- **Temperature scenes** (`sensor.controme_scenes`, diagnostic): number of scenes in Controme. The attribute `scenes` lists every scene with ID, name and the rooms it contains (`[{id, name, rooms}]`), e.g. to find the scene ID for `controme.activate_scene`. Every listed room belongs to the scene, whether the scene is currently active there or not.
- The scene list is read in the background during setup, then at most every 10 minutes and after `controme.activate_scene`. Right after a start it can be missing for a few seconds. If it cannot be read (timeout 30 seconds), the last list is kept.

### Hub Device Information
If the Controme system reports its software date, branch and hardware via `/info/`, they are shown as software and hardware version of the hub device. Many firmwares report nothing there; then the device stays as it is. CPU load, temperature and uptime of the Controme system are not available through the API.

## Dashboard Panel

The integration adds a panel "Controme" to the Home Assistant sidebar (`/controme-dashboard`) for all users. It works without any configuration; all rooms are released for changes from the panel unless you restrict this (see below). The panel makes no requests outside Home Assistant, the Controme logo in its header is a file of the integration itself, and it takes its colors and font from your Home Assistant theme, so it follows light and dark mode and your own theme. The design and the names of the views are the integration's own. The house icon in the header leads back to your default dashboard and the cog (admins only) to the options of the integration; on narrow screens, and when the Home Assistant sidebar is set to always hidden, the menu button at the top left opens the Home Assistant sidebar.

- **Room names:** the panel shows the names Controme reports (the integration gives them to the room devices, refreshed when the integration is loaded: Home Assistant start or reload). Renaming a device in Home Assistant does not change the name in the panel.
- **Übersicht:** one card per room with the current temperature, the target below the name, and, opened, the boost slider and the schedule. Cards and floors can be collapsed one by one. At the top, "Alle minimieren" and "Alle maximieren" reduce every card to its header or open it again (and open the floors, so the change is seen); "Alle einklappen" and "Alle aufklappen" close or open every floor and leave the cards as they are.
- **Details:** a temperature bar from 15 to 30 °C with current temperature (gray), target (dark mark, light in dark mode) and effective target (mark in the accent color: target minus total offset), one valve bar per output (raw value in the tooltip) and the numbers with 2 decimals. Return temperatures are listed separately, because Controme does not assign them to an output.
- **Folding in Details:** there "Alle aufklappen" and "Alle einklappen" open or close every floor; the cards themselves do not fold.
- **Verlauf:** the last 24 hours as a playable view of all rooms, the player stays at the top while the rooms scroll; the slider "Zeitraum" changes this to 3, 6 or 12 hours or to 2, 3, 5, 7 or 10 days (stored per browser, loaded again when the slider is released, with the keyboard after every step; from 5 days on in steps of an hour instead of 5 minutes, taken from the hourly statistics of Home Assistant), with the mean valve opening of the house over time. The last point comes from the live states. A card turns orange while a valve is open and is tinted in the accent color while all valves are closed and the room lost at least 0.1 K in 30 minutes (in one hour for the periods from 5 days on). Rooms without valve data stay neutral.
- **Rückblick:** the room name in Details and in the Verlauf opens the last 48 hours of this room: current temperature, target and valve opening. Valve data exist from the moment the sensors are enabled.

### Data sources
- Rooms, floors and icons: climate attributes `floor_id`, `floor_index`, `floor_name`, `room_id`, `room_icon` (read from `/rooms/`, at most every 10 minutes) and `outputs` (from `/outs/`). They are not written to the recorder database. A value that Controme does not report is left out, nothing is made up.
- Numbers with 2 decimals: the sensors current temperature, target temperature and total offset.
- History view: the 5 minute statistics of the recorder (`recorder/statistics_during_period`). Without the recorder the view says so and shows the current values, the other views keep working. Gaps stay open and are not interpolated.
- Valve history: the sensors `sensor.controme_<room>_output_<key>` (one per output) if they are enabled, otherwise the room mean from `sensor.controme_<room>_valve`, otherwise there are no valve bars in the history view. Both are enabled unless you disabled them yourself; the history of a sensor starts when it is enabled.
- The valve and output sensors are created as soon as `/outs/` reports outputs for a room, also later without a reload.
- On relay systems the outputs are only 0 or 1, so a valve bar then looks almost empty. With the option "Relay outputs" (see "Options") the bars show 0 and 100 %.

### Which rooms the panel may change
Settings -> Devices & Services -> Controme -> Configure -> "Rooms the panel may change". **By default all rooms are released**, also rooms that are added in Controme later. Remove a room from the list to lock it: its slider then shows "Nur Anzeige" and its schedule pauses. With an empty list everything is read only. As soon as the list does not hold all rooms, a room added later is locked until you add it. A room whose climate entity is disabled in Home Assistant cannot be selected; saving the options then stores the selected rooms as a list. A list saved by an earlier version stays as it is, also an empty one (for example after only the threshold was changed): select all rooms and save to release everything, the list is then dropped and later rooms are released too.

For a released room, the slider in the overview raises the target temporarily (from the current target up to +5 K, at most 30 °C, in steps of 0.5) for an explicit duration of 30 minutes to 3 hours. Releasing the slider or pressing Enter only opens a confirmation in the card; **only "Bestätigen" sends something**. The panel then shows "wird übernommen" until Controme reports the value or for at most 30 seconds. If a firmware reports the attributes of a running temporary value, the slider and its +5 K limit start from the permanent target, so a raise cannot be stacked, and the card shows e.g. "Danach: 21,0° um 17:30". The tested firmware does not report them, so the integration itself remembers a raise with a duration, also across a restart (attributes `raise_until` and `raise_previous_target`, not recorded). The card then shows the same display, the remaining time, ✕ to end the raise, the pencil to choose another duration and "Dauerhaft übernehmen". Each of these opens a confirmation first. The remaining time is **an estimate**: Controme treats the duration only as approximate. If Controme reports another value, the raise disappears from the card; if the planned end has passed and Controme still reports the value, the card says so. The integration never ends a raise on its own. The value is sent through the WebSocket command `controme/panel/set_temporary_temperature`, which checks on the server that the entity is a Controme climate entity, that its config entry is loaded and that it is on the list of exactly this entry, and only then calls `controme.set_temporary_temperature` for this one entity. Ending and keeping use `controme/panel/reset_temporary_temperature` and `controme/panel/keep_temporary_temperature` with the same checks; keeping sends the running value as the permanent target. The list stores entity registry IDs: a renamed entity stays on it, and another entity that later gets the same entity ID is not released. A list saved by an earlier version is still honored (its entity IDs are resolved via the registry) and is converted the next time you save the options.

### Hiding rooms and floors
Settings -> Devices & Services -> Controme -> Configure -> "Rooms the panel does not show" and "Floors the panel does not show". By default nothing is hidden. A hidden room is left out of the Übersicht, Details and Verlauf; a floor without visible rooms is left out as a whole, and the house curve of the Verlauf only counts the rooms shown. A hidden floor also hides rooms that are added to it in Controme later.

Hiding only concerns what the panel shows: the entities of the room, their data, their history and automations stay as they are, a weekly schedule of the room keeps running, and the list of rooms the panel may change is separate. In the schedule dialog a hidden room is not offered as a room to copy to or from. A room whose climate entity is disabled stays hidden. With several Controme systems each one hides its own rooms and floors.

### Weekly schedule
The Controme API has no call for the heating programs of the system, so this integration has its own weekly schedule per room. For a released room the card shows **Zeitprogramm** and the next switching point, e.g. "Zeitprogramm: 18,0° ab 22:00". The button opens the editor: a switch "Zeitprogramm aktiv", the days Monday to Sunday, up to 12 switching points per day (time and temperature, 5-30 °C in steps of 0.5), and buttons to use the shown day for Mon-Fri, Sat-Sun or all days. Nothing is stored before **Speichern**; a week without switching points removes the schedule of the room.

- **Saving sets nothing.** The schedule only acts at a switching point. After saving, the room keeps its current target until the next switching point; the value that the week would give for "now" is not sent, so a value set by hand is not overwritten. To have it at once, set the temperature yourself.
- The card shows the **next** switching point. If it is not today, the weekday stands in front of the time, e.g. "23,0° ab Mi 05:00" on a Tuesday evening.
- At the start of every minute the integration sets the target temperature of a due switching point **permanently** (the same as `climate.set_temperature`). A value equal to the current target is not sent again.
- While a temporary value runs (a raise of this integration, or `temporary_mode` reported by the firmware), the switching point does not end it. It becomes the value to return to: ✕ in the card sends it, and when the temporary value ends by itself the integration sets it. "Dauerhaft übernehmen", setting the temperature normally, switching the schedule off or removing the room from the list drops it. Attribute `schedule_return_target`, not recorded, kept across a restart; if the temporary value ended in the meantime, it is set with the first update. A failed write is tried again with the next update.
- Only rooms on the list above are switched; removing a room from the list pauses its schedule. Saving goes through the WebSocket command `controme/panel/save_schedule` with the same checks as a raise, the schedules are read with `controme/panel/schedules`.
- **From and to other rooms:** "Schaltzeiten aus anderem Raum übernehmen" puts the switching points of another room with a schedule into the editor (the switch "Zeitprogramm aktiv" stays as it is); nothing is stored before **Speichern**. Under "Beim Speichern auch übertragen auf" you tick other released rooms: saving then stores the same week and switch for them too and replaces their schedule, the button shows the number of rooms. Every room is saved through `controme/panel/save_schedule` with its own checks. If a room is refused, the others are still saved, the editor stays open and names the refused rooms. An empty week cannot be pushed.
- Times in the panel are shown in the time zone of Home Assistant, which the schedule uses, also if the browser is in another one.
- The schedules are stored in Home Assistant (`.storage/controme.schedules.<entry_id>`). Climate attributes `schedule_enabled`, `schedule_next` and `schedule_next_temperature`, not recorded.
- Switching points that fall into a restart or a time Home Assistant was not running are **not caught up**, so a value you set by hand in the meantime is not overwritten. On the day of the change to summer time a switching point between 02:00 and 03:00 does not happen; on the change back it may run twice with the same value.
- If a heating program in Controme also runs for the room, both switch against each other: switch it off in Controme for the rooms with a schedule here.
- Two Home Assistant instances on the same Controme system each switch their own schedules. Create a room's schedule on one instance only.

**What this list does not protect:** it **only** protects the write path of this panel. It does not protect against `climate.set_temperature`, the `controme.*` services, automations, the developer tools or other Home Assistant cards, and it is no user permission system. Every user can open the panel. Users with the permission to control an entity can change the released rooms; read-only users are refused by Home Assistant ("Unauthorized"), the panel shows this as an error, because it cannot tell these users apart beforehand.

### Left out on purpose
Elements without data behind them do not exist in the panel: no "then" value (except the reported end of a temporary value, see above) or switching points of the Controme heating programs (the weekly schedule above is this integration's own), no day/night display, no weather, no scene buttons, no free setting of the permanent target temperature, no calendar, no heating system or mode pages.

## Services

### `controme.set_temporary_temperature`
Sets a temporary target temperature for the selected Controme climate entities. Every selected entity is one request for exactly that room; there is no way to address all rooms at once.
- `temperature` (required): 5-30 °C in steps of 0.5
- `duration` (optional): approximate duration in minutes, 1-1440. Without a duration Controme uses its default duration.

Please note:
- The duration is only approximate. In a test the temporary value ended earlier than requested.
- Setting the temperature normally (`climate.set_temperature`) ends the temporary value, unless the option "Setting the temperature on the thermostat" is set to temporary; then use `controme.set_permanent_temperature` or `controme.reset_temporary_temperature`.
- The Controme API reports no status of the temporary mode (no end time, no permanent target temperature). The new value is shown right away and confirmed by a refresh about 10 seconds later. The attributes `temporary_mode`, `temporary_until` and `permanent_target_temperature` only appear if a Controme firmware reports these documented fields.
- To end a temporary temperature, use `controme.reset_temporary_temperature` (with firmwares that report the permanent target temperature, or for a raise with a duration that this integration remembers) or set the temperature normally.

```yaml
action: controme.set_temporary_temperature
target:
  entity_id: climate.controme_living_room
data:
  temperature: 21.5
  duration: 60
```

### `controme.set_permanent_temperature`
Sets the permanent target temperature of the selected Controme climate entities, one request per room, and ends a temporary value. With the default options this is what `climate.set_temperature` does; it is meant for systems where the option "Setting the temperature on the thermostat" is set to temporary.
- `temperature` (required): 5-30 °C

```yaml
action: controme.set_permanent_temperature
target:
  entity_id: climate.controme_living_room
data:
  temperature: 21
```

### `controme.reset_temporary_temperature`
Ends a temporary temperature of the selected Controme climate entities, one request per room. Controme has no reset call, but a normal target temperature ends the temporary value; so the service sends the permanent target temperature that Controme reports for the room (`perm_solltemperatur`) again, or else the value before a raise with a duration that this integration remembers. The permanent value itself does not change.
- No fields.
- If neither of the two values is known, nothing is sent and an error is shown. The tested firmware does not report the permanent target temperature, so there this happens unless a remembered raise is running; set the temperature normally instead.
- If Controme reports that the room has no temporary temperature, nothing is sent.

```yaml
action: controme.reset_temporary_temperature
target:
  entity_id: climate.controme_living_room
```

### `controme.activate_scene`
Activates a Controme temperature scene for the room of the selected climate entity. For safety, only scenes that contain **exactly this one room** are activated:
- `scene_id` (required): ID of the scene in Controme (1 or higher)
- `duration` (optional): approximate duration in minutes, 1-1440. Without a duration the scene stays active until the next switch.

How it works:
- Before anything is sent, the scene list of Controme is read. A scene contains all rooms it lists (rooms switched off in the scene in Controme are not listed); whether the scene is currently active in a room does not matter.
- The duration is not reliable on the tested firmware: a scene with a duration of 2 minutes was still active after 3.5 minutes. Similar to the temporary temperature, treat it as approximate.
- The listed room is matched by its name "Floor / Room" (compared case-insensitively, also with umlauts). The scene is only sent if it lists exactly one room, this room is the room of the selected entity and its name is unique in Controme.
- Scenes for several rooms, for example the default scene "*", are refused on purpose, as are unknown scene IDs and other rooms. In these cases nothing is sent and a translated error is shown.
- The request always contains the room ID, but the live test showed that Controme applies a scene to all rooms it lists, regardless of the room ID. The protection of the other rooms therefore relies only on the check above. If Controme reports that the scene was applied to other rooms as well, an error with these room names is shown and a warning is logged.
- To use a scene for one room, create a scene in Controme that contains only this room. Selecting several climate entities means one check and one request per room.
- The attribute `scenes` of a climate entity lists the scenes this check accepts for the room; `sensor.controme_scenes` lists all scenes.

```yaml
action: controme.activate_scene
target:
  entity_id: climate.controme_living_room
data:
  scene_id: 2
  duration: 60
```

## Examples

Lower a room while its window is open and restore the target afterwards (replace the entities with yours):

```yaml
automation:
  - alias: "Bathroom: lower heating while the window is open"
    triggers:
      - trigger: state
        entity_id: binary_sensor.bathroom_window
        to: "on"
        for: "00:02:00"
    actions:
      - action: scene.create
        data:
          scene_id: bathroom_before_window
          snapshot_entities: climate.controme_bathroom
      - action: climate.set_temperature
        target:
          entity_id: climate.controme_bathroom
        data:
          temperature: 16
      - wait_for_trigger:
          - trigger: state
            entity_id: binary_sensor.bathroom_window
            to: "off"
      - action: scene.turn_on
        target:
          entity_id: scene.bathroom_before_window
```

Warm up the bathroom for an hour on weekday mornings, without changing its permanent target:

```yaml
automation:
  - alias: "Bathroom: warm in the morning"
    triggers:
      - trigger: time
        at: "05:30:00"
    conditions:
      - condition: time
        weekday: [mon, tue, wed, thu, fri]
    actions:
      - action: controme.set_temporary_temperature
        target:
          entity_id: climate.controme_bathroom
        data:
          temperature: 23.5
          duration: 60
```

Get a notification when a room sensor stopped transmitting:

```yaml
automation:
  - alias: "Controme: sensor stopped transmitting"
    triggers:
      - trigger: state
        entity_id: binary_sensor.controme_transmission_problem
        to: "on"
        for: "00:30:00"
    actions:
      - action: notify.notify
        data:
          title: "Controme"
          message: >-
            {{ state_attr('binary_sensor.controme_transmission_problem', 'stale_sensors')
               | map(attribute='sensor') | select | join(', ') }} stopped transmitting.
```

## Troubleshooting

- **"Failed to connect" during setup:** open `http://<address>/get/json/v1/1/temps/` in a browser on the same network. It must show JSON with your floors. If not, check the address, that the server is reachable from Home Assistant (same network or routing, no VLAN block) and the house ID (try `2` in the URL).
- **The search finds nothing:** it only scans the network Home Assistant itself is in (a /24). Enter the address manually for other networks.
- **Setting a temperature fails with an authentication error:** the username or password is wrong or the Controme user may not change temperatures. Home Assistant asks for the credentials again; they are only checked by Controme when something is written, so setup cannot detect this.
- **All rooms are unavailable:** the server did not answer the last update. Check that it is running and reachable; the entities come back by themselves.
- **Valve or output sensors are missing:** they exist only for rooms that have outputs in `/outs/`. They are added with the next update after Controme reports them.
- **A return sensor is missing:** its Controme description does not name the return flow. Select it in the option "Additional return sensors", see "Options".
- **A room that was deleted in Controme is still there:** it stays as an unavailable device so that nothing is lost by a short glitch. Delete it on the device page (menu -> Delete); this is only offered for rooms Controme no longer reports.
- **Times of the transmission monitoring are off by hours:** the time zone of Home Assistant and of the Controme server differ, see "Time zone" above.
- **The panel shows an old version after an update:** reload the page without the cache (Ctrl+F5), in the mobile app close and reopen it.
- **Reporting a problem:** download the diagnostics (Settings -> Devices & Services -> Controme -> menu of the entry -> Download diagnostics) and attach them to the issue. They contain the room data as Controme reports it; the address, username and password are removed. For more detail enable debug logging on the same page.

## Supported Languages
- English
- German (Deutsch)

## Requirements
- Home Assistant 2026.8.0 or newer
- Controme heating system with API access

## Known Limitations
- Several Controme systems with the same haus_id are not supported. The IDs of devices and entities are built from haus_id, floor and room, so a second system with the same haus_id would collide with the first one. The haus_id (usually 1, sometimes 2) is entered during setup.
- The HVAC mode (Controme operation mode) cannot be switched from Home Assistant. The firmware tested rejects the documented API call for it (HTTP 400).
- Controme scenes can only be activated if they contain exactly one room (see `controme.activate_scene`). Scenes for several rooms or all rooms are refused, there are no scene entities.
- The duration of a temporary temperature is only approximate, and the API reports no status of the temporary mode. `controme.reset_temporary_temperature` needs a permanent target temperature reported by the firmware or a remembered raise; setting the temperature normally always ends it.
- A raise remembers the target it found as the value to return to. On the tested firmware a temporary value set outside this integration (a scene, the Controme interface, a service call without duration) cannot be recognized, so ending a later raise then returns to that temporary value as the permanent target. The confirmation shows the value before anything is sent.
- Heating programs (schedules) of the Controme system cannot be switched or shown: the API has no call for it. The weekly schedule of the panel is the integration's own and runs only while Home Assistant runs, see "Weekly schedule".
- CPU load, temperature and uptime of the Controme system are not available through the API. Software and hardware version are only shown if the firmware reports them.
- The integration cannot tell relay outputs (0/1) from valve positions (0-100), the API does not report the hardware. For relay systems switch on the option "Relay outputs"; the binary sensor "Valve open" works for both. Outputs are read only, they cannot be set.
- If Controme reports the operation mode as a number, it is read as 0 = cooling, 1 = off, 2 = heating, 3 = on. Controme does not document these numbers; the order follows the IP-Symcon module for Controme.
- Further room sensors are only created if their description clearly names humidity or temperature. Other sensor types (e.g. of a room controller or a wireless thermometer) are not created.
- The total offset keeps the unit °C (with the temperature device class) for compatibility; for Fahrenheit users the converted value of this difference is not meaningful. The control deviation uses K with the device class for temperature differences, so Home Assistant converts it correctly as a difference.
- Floors without rooms and rooms without their own ID are shown, but neither a target temperature nor a temporary temperature can be set for them.
- The allowlist of the dashboard panel only protects the panel itself, see "Which rooms the panel may change".
- The transmission monitoring entities use the haus_id in their IDs as well (e.g. `1_transmission_problem`), so they are affected by the same haus_id limitation.

## Support

If you have any issues or feature requests, please:
1. Check the [Issues](https://github.com/flame4ever/homeassistant-controme-integration/issues) page
2. Create a new issue if your problem isn't already listed

## Disclaimer

This is an independent community project. It is not affiliated with, endorsed by or supported by Controme GmbH. "Controme" and the Controme logo are trademarks of their owner and are used only to identify the system this integration works with.

## License

This project is licensed under the GNU General Public License v3.0 - see the [LICENSE](LICENSE) file for details.

[releases-shield]: https://img.shields.io/github/release/flame4ever/homeassistant-controme-integration.svg
[releases]: https://github.com/flame4ever/homeassistant-controme-integration/releases
[license-shield]: https://img.shields.io/github/license/flame4ever/homeassistant-controme-integration.svg