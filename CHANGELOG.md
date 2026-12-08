# Changelog

All changes to Printer Buddy, newest first.

################################2026-12-01 intensivecarebear80 print/toolchanges-alerts-preheat################################

## Tool-change stats, temperature alerts and chamber preheat

- **Tool-change stats** (multi-nozzle printers such as the Snapmaker U1): measured live from Moonraker's status. A change starts when `toolhead.extruder` switches and ends when the head is moving and extruding again; the filament pushed through in between counts as purge (grams at 1.24 g/cm³). Approximate, from status updates a few times a second. The printer view has `toolchanges` (count, seconds, purge grams) during a print; each finished print's summary (count, per tool, total/average/longest time, purge) is kept, the last 30 per printer, at `GET /api/printers/{id}/toolchanges`, and the finish/fail/cancel notification gains a line like "8 tool changes · 4m 12s · ≈3.1 g purge".
- **Temperature alerts**: per-printer rules `{sensor, above, below, printing}` (`GET`/`PUT /api/printers/{id}/temp-alerts`, up to 20, sensors the printer has, −40 to 500 °C). An alert fires once per crossing and can fire again after the reading is 2 °C back inside; a "below" limit on "only while printing" waits until the print has run 10 minutes. Sent through the configured notifications with a camera snapshot, and as a `temp_alert` event for the page.
- **Chamber preheat**: `POST /api/printers/{id}/preheat {target, command, file?}` sends the printer's own heat-up command (default `CHAMBER_HEAT`; `{target}` is replaced by the target) in the background, waits until the chamber sensor reaches the target and the command has finished (up to 4 hours), sends a `preheat_ready` event, then starts `file` if given. `DELETE` stops waiting (a command already running on the printer carries on); `GET` returns the saved command and target. Its state is in the printer view as `preheat`.

*Why:* to catch hot stepper drivers or a cooling chamber before they ruin a print, start enclosure prints only once the chamber is warm, and tune tool-change purges.

Lines changed:
- `app/printers/toolchanges.py` — new: the tool-change tracker
- `app/printers/moonraker.py` — 25 import it; 116–118 a tracker per printer and `on_toolchanges`; 282–287 feed it each status update; 794–795 `toolchanges` in the view
- `app/printers/manager.py` — 18, 20 imports; 38–50 `PREHEAT_MAX`, `TEMP_ALERT_GAP`, `toolchange_text()`; 60–63 alert and preheat state; 92 hook up the tracker; 175 `preheat` in the view; 192 check the alert rules on each update; 318–448 preheat, temperature alerts and keeping tool-change summaries; 473–477 tool changes in the finish notification
- `app/main.py` — 1396–1465 `preheat()`, `temp_alerts()`, `toolchanges()`; 2140–2142 their routes
################################2026-12-05 intensivecarebear80 themes/fluidd-import-review-2################################

## Fluidd/Mainsail theme import: the second review

- A statement at-rule ending in a semicolon (`@charset "utf-8";`) no longer swallows the rule after it.
- When a panel, button or page rule's animation name can't be read (`animation: var(--a)`), every kept `@keyframes` may only change how things look, so an animation can't resize or move a panel.
- A chunked download that ends before its last chunk is an error (`HTTPStream.chunks`), not the end of the body, so a cut-off file can't become part of a theme.
- Hex colours must have 3, 4, 6 or 8 digits (`THEME_COLOR`, also used for a listed theme's colours and swatch).
- A downloaded picture or font that isn't one (empty, or not starting like a PNG, JPEG, GIF, SVG, WOFF/WOFF2, TTF or OTF) is left out with everything that points at it. If nothing usable is left and there's no valid colour or mode, the current theme stays (404).
- On a first import (no theme folder yet), a failed settings save removes the new files instead of leaving them served.
- Two earlier entries corrected: a folder with nothing usable keeps the current theme only when the UI settings give no valid colour or mode either, and only Mainsail has a sidebar picture to copy.

*Why:* CodeRabbit's second review of PR #24.

Lines changed:
- `app/core/fluidd_theme.py` — 61, 65–67 a statement at-rule ends at its semicolon; 219–221, 226–227, 266, 275 unreadable animation names keep keyframes to looks
- `app/core/net.py` — 142–145 a chunked body cut off is an error
- `app/main.py` — 522 `THEME_COLOR` digits; 759–769, 771, 774, 779 leave out files that aren't pictures or fonts, and what points at them; 822–823 `_restore_theme_dir()` on a first import; 828–839 `THEME_MAGIC`, `_theme_asset_ok()`
- `CHANGELOG.md` — the 2026-12-05 review entry and the 2026-11-28 import entry, as above

################################end of entry################################

################################2026-12-05 intensivecarebear80 themes/fluidd-import-review################################

## Fluidd/Mainsail theme import: the review's edge cases

Fixes what CodeRabbit found in the import (PR #24).

- **Translating custom.css:**
  - Braces and semicolons inside quoted strings (`content: "}"`, `"a;b"`), and commas inside `:not(…)`, no longer split rules or declarations.
  - A selector that only rules `.v-btn` out (`:not(.v-btn)`) isn't taken for a button.
  - `:focus` / `:focus-visible` button styles stay keyboard-focus styles instead of becoming hover styles.
  - `url()`s under `/server/files/config/` are read from the config folder instead of being refused; `..` is still refused.
  - A declaration's files are asked for all at once, so a dropped declaration never leaves a file to download, and one bad file no longer drops the rule's other declarations.
  - `@keyframes` are kept only when a kept rule uses them. Ones used only by `::before`/`::after` overlays may move and size them; others may only change how things look, so an animation can't resize a panel.
  - Every block that ends up producing nothing counts as dropped.
- **Downloading:** a file from the printer must come back HTTP 200 with its whole `Content-Length`, within 60 seconds and under its size cap. The cap is checked before a declared chunk is read (`HTTPStream.chunks(limit=…)`), so the peer can't push memory past it.
- **Reading the printer:** if Moonraker times out or refuses the theme folder or the UI settings, the import stops with 502. Only an answer that they don't exist counts as "nothing there".
- **What's imported:** a colour only counts once it's valid. When the folder has nothing usable (only a README, say) and the UI settings give no valid colour or mode, the current theme is left alone (404); a valid colour or mode alone still imports. With the logo left out, custom.css can't bring the logo file back.
- **Saving:** the new files go into a folder of their own and are swapped in only once all are written. The old folder is kept until the setting is saved, and put back if that fails, so a full disk or a failed save leaves the current theme as it was.
- `app/core/fluidd_theme.py` (new in this PR) carries the header AGENTS.md gives for new files.

*Why:* review of PR #24.

Lines changed:
- `app/core/fluidd_theme.py` — 3–5 header; 48–55 `_skip_string()`; 57, 60–63, 67–71 `_blocks()` skips quoted strings; 77–96 `_split()`; 124–125, 132, 134–135 `:not(.v-btn)`, focus stays focus; 160, 169 `_decls()` splits outside strings, keyframe kinds; 180–181, 184–198 `resolve()` with the `/server/files/config/` prefix; 201–203, 206–207, 209–222 `urls()` all-or-nothing, `animations()`; 228–231, 238, 248, 252, 255–283 keyframes after the rules, selectors split outside brackets, dropped counted
- `app/core/net.py` — 135–137, 139, 145–146, 150, 153–156 `HTTPStream.chunks(limit=…)`
- `app/main.py` — 645–647, 649–658, 660–680 `PRINTER_FILE_DEADLINE`, `_printer_file()` checks status, length, size and time, `_missing()`; 684–685, 698–702, 705, 707–717, 719, 721–725, 727–729, 733–734, 738, 740–742 the import stops on read failures, validates the colour, keeps the logo out, picks files all-or-nothing; 759–760, 763–772 nothing usable leaves the theme, saving through a new folder; 776–821 `THEME_NEW`, `THEME_OLD`, `_rmtree()`, `_replace_theme_dir()`, `_restore_theme_dir()`, `_drop_old_theme_dir()`
################################2026-12-05 sterling m DOCKER################################

## The Docker rebuild message quotes its values and says to wait for prints

The build choices in the rebuild message are quoted for the shell, and the message says to run `up -d` once no printer is printing or paused. *Why:* a value with a space, such as `ui, notify`, broke the copied command, and `up -d` restarts Printer Buddy, which can end a timelapse being recorded.

Lines changed:
- `app/core/components.py` — 18 import `shlex`; 44 quote the values; 46 wait for prints

################################end of entry################################

################################2026-12-05 sterling m DOCKER################################

## Docker can build with advanced notifications and nightly parts

The Docker build takes `PB_NOTIFY=advanced` for the advanced notifications and `PB_NIGHTLY=ui,notify,timelapse` to take any of those parts from nightly. The rebuild message on the web page now fills in the box's current build choices and says that Printer Buddy itself comes from the checked-out branch. *Why:* advanced notifications and dev builds couldn't be picked on Docker, and running the old message as shown rebuilt with the defaults.

Lines changed:
- `docker/Dockerfile` — 14–18 the two build settings; 27 write them for the parts download
- `docker/docker-compose.yml` — 20–21 pass them to the build
- `app/core/components.py` — 43–46 the rebuild message
- `docker/README.txt` — 12–14 the new build choices; 23 updating

################################end of entry################################

################################2026-12-05 sterling m DOCKER################################

## The Docker image builds and runs, with a box ID, remote access and AI

The image no longer copies a `ui` folder that isn't in the repository: it downloads the UI, notifications and timelapse parts while it builds, from the `stable` releases, or the nightly ones with `PB_CHANNEL=nightly`. It now includes `bambu-convert`, without which Printer Buddy didn't start. On start, `docker/entrypoint.sh` keeps `printer-buddy.env` in `/data`, writes the container's `PB_*` and `PORT` variables into it, and asks for a box ID if there is none; `PB_REMOTE=on` sets up the share-link tunnel and `off` removes it. If either fails, Printer Buddy starts anyway and tries again at the next start. `PB_AI=lite`, `basic` or `heavy` at build time installs the AI libraries, and the model is downloaded into `/data/ai` at start. `/api/components` works without `git`; updates and part changes from the web page answer with how to rebuild instead. *Why:* the image couldn't be built (#29), and a Docker box had no box ID, share links from outside, AI or updates page.

Lines changed:
- `docker/Dockerfile` — 3 install curl; 7–9 copy `bambu-convert`, `scripts/common.sh`, the example settings and the entrypoint instead of `ui`; 10–26 channel and AI settings, AI libraries and the parts; 32 start through the entrypoint
- `docker/entrypoint.sh` — new, 1–35
- `docker/docker-compose.yml` — 17–19 pass `PB_CHANNEL` and `PB_AI` to the build; 27 `PB_REMOTE`
- `app/core/components.py` — 42–44 `DOCKER` and the rebuild message; 133–134 core's row on Docker
- `app/core/updater.py` — 100–103 a missing `git` reads as no answer
- `app/main.py` — 877–878 changes from the web page on Docker answer with the rebuild message
- `app/ai/model_download.py` — 24–25 the model's repository on Docker
- `README.md` — the Docker paragraph taken out after 31; it's in `docker/README.txt`
- `docker/README.txt` — new, 1–23

################################end of entry################################

################################2026-11-29 sterling m thermals/fluidd-sensors################################

## TMC5262 drivers, hidden `_` sensors, and humidity, pressure and gas

The temperature list now also includes TMC5262 stepper drivers (named "X driver"… like the TMC2240), leaves out sensors whose name starts with `_` (Klipper's way of hiding an object; fans are unchanged), and gives a `temperature_sensor` its `humidity`, `pressure` and `gas` when its chip reports them (the `aht10`, `bme280`, `htu21d`, `sgp40` or `sht3x` object of the same name). `gas_voc` is true for an SGP40, whose gas reading is a VOC index. *Why:* Fluidd shows all of these and Printer Buddy didn't.

Lines changed:
- `app/printers/moonraker.py` — 48 TMC5262; 49 the sensor chips with extra readings; 126 the chip of each sensor; 328–331 find and subscribe to them; 1139–1141 leave out `_` sensors; 1144–1145, 1149–1150 humidity, pressure, gas and `gas_voc`

################################end of entry################################

################################2026-11-29 sterling m thermals/chamber-match################################

## The chamber is never a fan or a Pi case

A chamber sensor is now a `temperature_sensor` or `heater_generic` whose name has chamber, cavity or enclosure in it, or is just `case`, and has no "fan" in it. Fans are ruled out first: a `temperature_fan chamber_fan` sorts with the temperature fans, a `fan_generic enclosure_fan` with the fans, and neither fills `chamber` in the printer view, and `case` no longer matches names like `pi_case`. *Why:* a fan's own thermistor or a Raspberry Pi case sensor was taken as the chamber temperature.

Lines changed:
- `app/printers/moonraker.py` — 51 `case` only as the whole name; 722 the printer view's chamber skips fans; 1126 the Thermals order's chamber group skips fans

################################end of entry################################

################################2026-11-29 intensivecarebear80 thermals/order-and-drivers################################

## Temperatures in a set order, driver and probe temperatures, and the chamber temperature in the printer view

The temperature list is now ordered: the nozzles in number order (extruder, extruder1, extruder2…), the bed, chamber sensors (names with chamber, cavity, enclosure or case), other heaters, temperature fans, then every other sensor, then fans. It also includes stepper drivers that report a temperature (`tmc2240 …`, named "X driver", "Y driver"…, subscribed for `temperature` only), `temperature_probe …` and `z_thermal_adjust`. A TMC2240 reports its temperature as null while its motor is off; it stays in the list instead of being left out until the motors are enabled. "Mcu" in a sensor name shows as "MCU". The printer view now has `chamber` and `chamber_target`, from the first `temperature_sensor`, `temperature_fan` or `heater_generic` whose name says chamber, cavity, enclosure or case (on a Snapmaker U1, `temperature_sensor cavity`); both are `null` when the printer has no such sensor. *Why:* on a Snapmaker U1 the nozzles were split around the cavity sensor, and the XY driver temperatures were missing, even while the printer was idle.

Lines changed:
- `app/printers/moonraker.py` — 48–50 the extra temperature objects and the chamber pattern; 85–87 driver names; 89 MCU; 322–325 subscribe to them; 716–718 find the chamber sensor; 778–779 `chamber` and `chamber_target`; 1113–1127 order the list; 1129–1131 keep a driver whose temperature is null

################################end of entry################################

################################2026-11-28 intensivecarebear80 mmu/u1-auto-refill################################

## Snapmaker U1: the MMU view reports Auto-Refill

On a Snapmaker U1 (AFC Lite), the MMU view now includes `refill`: `on` is the firmware's Auto-Refill setting and `any_color` is its "allow auto-refill with different colours" option, both read from `print_task_config`. *Why:* AFC Lite has no per-lane runout and no `SET_RUNOUT` command, so the web UI's "Runout to" menu did nothing on a U1; the UI now shows the U1's own Auto-Refill switches instead, set with `SET_PRINT_PREFERENCES AUTO_REPLENISH_FILAMENT` / `REPLENISH_IGNORE_COLOR`.

Lines changed:
- `app/printers/moonraker.py` — 895–903 build the AFC view, then add `refill` when `print_task_config` has `auto_replenish_filament`
################################2026-11-28 intensivecarebear80 themes/fluidd-import-logo################################

## The Fluidd/Mainsail import can leave the logo out

`POST /api/printers/{id}/theme/import` takes `"logo": false` to import a theme without its logo picture (it defaults to `true`, as before). *Why:* the logo in a printer's theme folder is often Fluidd's or the printer maker's, not one that belongs next to Printer Buddy's name.

Lines changed:
- `app/main.py` — 666–667 read `logo` from the request; 701–702 skip the logo picture when it's `false`

################################end of entry################################

################################2026-11-28 intensivecarebear80 themes/fluidd-import-labels################################

## Imported Fluidd button styles leave the Thermals sensor names alone

The Fluidd/Mainsail theme import no longer applies button styles to the sensor names in Thermals (`.pb-tname`), which are buttons that look like labels. *Why:* an imported neon button style turned every sensor name into a button-shaped pill. Re-import the theme to pick this up.

Lines changed:
- `app/core/fluidd_theme.py` — 30–32 `BUTTON` leaves out `.pb-tname`

################################end of entry################################

################################2026-11-28 intensivecarebear80 themes/fluidd-import################################

## Import a Fluidd or Mainsail theme from a printer

`POST /api/printers/{id}/theme/import` with `{"source": "fluidd"}` (or `"mainsail"`) reads that printer's theme folder through Moonraker (`config/.fluidd-theme` or `config/.theme`) and its saved UI settings, and turns them into this box's theme: the primary colour becomes the accent, dark or light becomes the mode, the background and logo pictures are copied (and, from Mainsail, the sidebar picture), and `custom.css` is translated by the new `app/core/fluidd_theme.py`. Fluidd and Mainsail are Vuetify apps, so their CSS styles Vuetify classes; the translator maps each rule's selector to the matching Printer Buddy part (`html`/`body` and their `::before`/`::after` overlays, panels, panel title strips, panel titles, the top bar, the side rail and its buttons, ordinary buttons with their hover, pressed and disabled looks), keeps only look properties (backgrounds, blur, borders, shadows, colours, opacity, fonts, transitions, animations; position and size only on overlays), keeps `@keyframes`, `@font-face` and `:root` variables, and drops everything else. Every `url()` must be a picture or font in the printer's config folder; those files are copied, and the result goes through the same `theme.css` checks as a theme from the list. The response says how many rules of each kind were kept and how many were left out. *Why:* the per-printer copy only took backgrounds and blur, and was removed; a translated import lets anyone reuse the Fluidd theme they already have.

Lines changed:
- `app/core/fluidd_theme.py` — new: the custom.css translator
- `app/main.py` — 638–728 `FLUIDD_SOURCES`, `_printer_file()` and `printer_theme_import()`; 1980 the route

################################end of entry################################

################################2026-11-28 sterling m overlay-fix-u1################################

## Nozzle temperature follows the tool that's printing

On printers with more than one tool (Snapmaker U1), Nozzle on the camera overlay, the printer page and quick view now shows the active tool's temperature and target instead of always the first tool's, which stayed cold while another tool printed. *Why:* the overlay showed 29° mid print.

Lines changed:
- `app/printers/moonraker.py` — 764–765 read the active extruder (`toolhead.extruder`)

################################end of entry################################

################################2026-11-27 sterling m installer/review-fixes################################

## Safer backup and restore, and remote.sh applies its change

`./scripts/remote.sh on|off` now restarts Printer Buddy so the change takes effect (the app reads Remote access when it starts), and exits with an error when it can't save the setting or when setting up or removing the tunnel fails, instead of always succeeding. A backup now copies the database through SQLite, so a write in progress can't leave a half-written copy, and says "Backup failed" (and keeps nothing) when a copy fails instead of "Backup saved". A restore copies the backup's `data/` and `printer-buddy.env` next to yours first, swaps both in, and only then deletes your old ones; if any step fails both of yours are put back and it says so. Only one restore can run at a time; a second one stops with "Another restore is running" before changing anything. Update no longer deletes `/usr/local/lib/print-buddy-streamer` when the printer-side camera streamer (`~/print-buddy-streamer`) is installed on the same machine, since that streamer keeps mjpg-streamer there. The "Remote access isn't finished" message now says to run `./scripts/remote.sh off` and then `on`, which also fixes a missing box ID. *Why:* review of the installer split.

Lines changed:
- `scripts/remote.sh` — 17–29 save the setting (stop if that fails), set up or remove the tunnel directly, restart, and return the result
- `scripts/common.sh` — 381–391 backup through SQLite with checked copies; 392–430 restore through temporary copies of `data/` and `printer-buddy.env`, putting both back on failure, one restore at a time (401–402 the lock); 464–466 keep the streamer folder when the printer-side streamer uses it
- `app/core/tunnel.py` — 155 the recovery message

################################end of entry################################

################################2026-11-27 sterling m layout/requirements-and-helper################################

## Requirements files in one folder, the root helper next to the scripts

The four requirements files are now `requirements/core.txt`, `requirements/ai.txt`, `requirements/ai-lite.txt` and `requirements/ai-gpu.txt`, and the root helper's source moved from `tools/restart.sh` to `scripts/restart.sh` (`tools/` is gone). The installed helper is still `/usr/local/lib/printer-buddy/restart.sh`. *Why:* fewer loose files in the Printer Buddy folder.

Lines changed:
- `requirements.txt`, `requirements-ai.txt`, `requirements-ai-lite.txt`, `requirements-ai-gpu.txt` — moved to `requirements/`
- `tools/restart.sh` — moved to `scripts/restart.sh`
- `app/core/updater.py` — 252, 274–275 install from `requirements/`
- `scripts/common.sh` — 262 copies the helper from `scripts/`; 322 installs `requirements/core.txt`
- `docker/Dockerfile` — 3 copies `requirements/core.txt`

################################end of entry################################

################################2026-11-27 sterling m docs/ai-page################################

## The AI write-up moved to the docs site

`docs/AI.md` is gone. Its model details, limits, how it was made and every credit (datasets, ideas, software) are now the docs site's [How the AI was made](https://docs.printerbuddy.ca/developers/ai-model/) page, and what's sent with Help improve the AI is on its AI failure detection page. The README links there. *Why:* the docs site is where the rest of Printer Buddy's documentation lives, and `docs/AI.md` had fallen behind it (only the basic model, old menu names).

Lines changed:
- `docs/AI.md` — removed
- `README.md` — 38 links to the docs site page

################################end of entry################################

################################2026-11-27 sterling m installer/split-scripts################################

## The installer menu is split into one script per job

`./install.sh` no longer opens a menu. On a new box it still walks through the setup questions and installs; after that it reinstalls with the current setup, and `./install.sh --setup` reopens the setup questions and applies the changes. Its flags (`-y`, `--port`, `--ui`, `--ai`, `--video`, `--notify`, `--remote`, `--stream`, `--channel`, `--parts`, `--streamer`) work as before. `./update.sh` is now the full update the menu's Update did: the code, its parts, the root helper, camera access, the service file and a restart. The menu's other choices are their own scripts in the `scripts` folder: `./scripts/uninstall.sh`, `./scripts/backup.sh` and `./scripts/backup.sh restore`, `./scripts/port.sh [number]`, `./scripts/remote.sh on|off` and `./scripts/printer-streamer.sh light|basic|advanced`. The installer's shared code is `scripts/common.sh`. Messages that pointed at menu items now name the script to run, and "Press Enter to go back" now says "Press Enter to continue". *Why:* one script per job is quicker to run and easier to follow than a menu.

Lines changed:
- `install.sh` — whole file: 13–17 usage; 19 loads `scripts/common.sh`; 21–28 setup questions on a first run or with `--setup`, otherwise a reinstall; 30–57 the flags, as before (34 adds `--setup` to the usage)
- `scripts/common.sh` — new: the installer's settings and functions (from `install.sh` 19–571 and 605–732, without the menu and the backup menu); 65 "continue"; 160–176 port messages, and `change_port` takes a port number; 179, 181, 548 remote messages; 603, 613, 629 setup-question wording
- `update.sh` — whole file: runs the full update (15 loads `scripts/common.sh`)
- `scripts/uninstall.sh`, `scripts/backup.sh`, `scripts/port.sh`, `scripts/remote.sh`, `scripts/printer-streamer.sh` — new
- `app/core/components.py` — 248, 254 say to run `./update.sh`
- `app/core/tunnel.py` — 155, `app/main.py` — 1036, 1038 say to run `./scripts/remote.sh on`
- `README.md` — 23 `./scripts/port.sh`; 28 what `./update.sh` does

################################end of entry################################

################################2026-11-26 sterling m themes/list################################

## Themes from the theme list replace copying a Fluidd or Mainsail theme

`GET /api/ui/themes` lists the themes in the `printer-buddy/printer-buddy-themes` repo (read from GitHub, kept for an hour), and `POST /api/ui/theme/pick {"id"}` downloads one and saves it as the box's theme for every device: dark and light colours, a text and a monospace font, background, logo and side-bar pictures, and a `theme.css`. Colours and font names are checked, file names may only use letters, numbers, `.`, `_` and `-`, pictures and fonts are up to 15 MB each (20 files at most), and every `url()` in `theme.css` must point at the theme's own pictures or fonts; a `theme.css` with `@import`, `image-set()`, `expression()`, `javascript:`, bindings or backslashes is refused. A theme that fails to download or check leaves the current theme as it was. `PB_THEMES_URL` in `printer-buddy.env` points the box at another copy of the list, to try a theme before submitting it. The Fluidd / Mainsail copy (`/api/printers/<id>/theme`) is removed; a theme copied before keeps showing until another is picked. *Why:* anyone can now add a theme to the list with a pull request, and a theme can restyle all of Printer Buddy instead of the few parts a Fluidd or Mainsail theme had that fit.

Lines changed:
- `app/main.py` — 512–635 replace the Fluidd / Mainsail copy with the theme list (`ui_themes`, `_theme_css`, `ui_theme_pick`); 1882–1883 add the two routes and remove `/api/printers/<id>/theme`
- `app/main.py`, review fixes — 517 `url()` is read by its own quote style; 549–551 a list entry whose `swatch` isn't a list gets no swatch instead of failing the whole list; 566–567 a `theme.css` with any `url(` that can't be read as a plain file name is refused; 652–653 theme files are sent with `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox` and `X-Content-Type-Options: nosniff`, so an SVG opened on its own can't run script (pictures, fonts and `theme.css` used by the page are unaffected)

################################end of entry################################

################################2026-11-26 sterling m security/update-output################################

## Updating shows every step and what it found

An update now says what it's doing and what it found at each step: the new changes it pulled (up to 10, then how many more) or that it was already up to date; the restart helper and sudo rule (with a note that sudo may ask for a password, and without visudo's "parsed OK"); camera access; the old share tunnel service, old camera streamer files, old go2rtc and old system packages (none, moved, removed, or kept and why); the box ID; each part (updated, or already up to date); the Python libraries; the camera streamer; the service file; the restart; and where Printer Buddy is running. *Why:* most steps ran without a word, so a long update looked stuck and the sudo password prompt came with no reason.

Lines changed:
- `app/core/updater.py` — 118, 125–134 list the new changes after pulling, or say it's up to date; 183, 203–204 say when a part is already up to date (not a second time for the streamer, 386); 227, 232 a "Parts:" heading and "updated to"; 252–254 the Python libraries; 397 the camera streamer is ready
- `install.sh` — 212 "Restarting Printer Buddy..."; 246 the service file; 260, 266, 269 the restart helper and sudo rule; 283–288 camera access; 340 where Printer Buddy is running; 348 the box ID; 419–425, 432–434, 440–442, 451–455, 457–472 the old share tunnel service, camera streamer files, go2rtc and system packages

################################end of entry################################

################################2026-11-25 sterling m security/box-key################################

## A new box makes its own key before asking for its box ID

When the installer asks the relay for a new box ID, it now makes the box key itself, saves it as `PB_BOX_KEY` first and sends it (`{"key": "..."}`). Asking again, after a timeout or on the next install run, sends the same key and gets the same ID. A box whose old ID was refused makes a new key the same way. *Why:* the relay can be slow to answer ("busy, try again"); before, every new try made a new ID the box never got, and used up the network's 5 new IDs a day.

Lines changed:
- `install.sh` — 483–489 a new box makes and saves its key, then sends it; 495–496 the same when its old ID is refused; 508 add `new_box_key`

################################end of entry################################

################################2026-11-24 sterling m security/own-copies################################

## Printer Buddy keeps its own ffmpeg, ustreamer and go2rtc; no more apt installs

Printer Buddy no longer installs system packages, and checks every download before using it: files from GitHub (go2rtc, cloudflared, mjpg-streamer and Printer Buddy's own parts) against the sha256 GitHub lists for them, ffmpeg against the .md5 its site publishes; a download that doesn't match is refused. A download is written to a temporary file and only put in place once complete, so a failed one never leaves a broken program behind. ffmpeg (timelapses, converted cameras, the Bambu X1/H2 camera) and go2rtc are always Printer Buddy's own copies in `data/streamer-bin`, downloaded on first use, with the system ones only as a fallback if the download fails. ustreamer (basic and advanced streamer) has no ready-made download, so Printer Buddy takes the box's own distro package with `apt-get download` (no root), and unpacks the program into `data/streamer-bin` and any libraries the box lacks into `data/streamer-bin/lib`; a retry after a failed library download replaces what the first try copied. A new install makes its Python environment without the python3-venv package when that's missing. On the next installer run from the menu, the installer asks before removing each of ffmpeg, ustreamer, v4l-utils and python3-venv, and only offers it when Printer Buddy's own install command for it is in apt's history and nothing else installed depends on it. It asks before removing the old `/usr/local/bin/go2rtc` too, and only offers it when the box uses the advanced streamer (the only reason Printer Buddy ever put it there), no package owns it, no service file mentions it and nothing is running it. The Bambu camera's ffmpeg install also works again: it called `updater.root`, which no longer exists. *Why:* those packages were installed as root and Printer Buddy couldn't control or remove them, and a damaged or swapped download would have been run as-is.

Lines changed:
- `app/core/camera.py` — 15, 23, 28 imports; 59–68 add `_publish` (temporary file, then swapped into place); 71–84 `_ensure_go2rtc` uses Printer Buddy's own copy first, the system one only as a fallback, and checks the download's sha256; 88–111 same for `_ensure_ffmpeg`, checked against its .md5
- `app/main.py` — 68 put `data/streamer-bin` first on `PATH`, so timelapses and the Bambu camera find Printer Buddy's own ffmpeg; 1774–1775 fetch ffmpeg at start when timelapses are on
- `app/printers/native.py` — 22 drop the unused `shutil` import; 43, 46–48 get ffmpeg through `_ensure_ffmpeg` for the Bambu camera
- `app/core/updater.py` — 26 import `hashlib`; 59–75 add `check_sha256` and `github_asset`; 195–196 check each part's sha256; 335, 357 mjpg-streamer and go2rtc through `github_asset`; 274–323 add `_deb_extract`, `_installed` and `fetch_ustreamer` (317 replaces a library copied by an earlier try); 346–350 the basic and advanced tiers fetch ustreamer, go2rtc is always Printer Buddy's own; 385 (×2) drop the "install ffmpeg" message
- `app/core/streamer.py` — 61–62 give the streamer `data/streamer-bin/lib`; 65–67 fetch ffmpeg for the advanced tier
- `install.sh` — 246 (×6) remove `ensure_ffmpeg`; 272 (×10) `camera_setup` no longer installs packages; 301–311 make the venv without python3-venv when it's missing; 423–430 `legacy_cleanup` asks before removing the old `/usr/local/bin/go2rtc` (427–428); 431–441 and before removing each package Printer Buddy installed (439); 627 drop the `ensure_ffmpeg` call from the setup menu

################################end of entry################################

################################2026-11-25 sterling m security/tunnel################################

## Box ID and key from the relay; share tunnel runs under Printer Buddy, only while a share link is active

Printer Buddy now runs the share tunnel itself: it downloads its own `cloudflared` into `data/streamer-bin` and starts it as its own process, with no root, only while a share link is active. After 3 days with no active share link it stops the tunnel and tells the relay to hold its ID; the next share link gets the same ID and address back. The installer gets the box's ID and key from the relay at install (and on the next update for boxes installed before this; a box keeps its own ID, sending its tunnel key if it has one) and saves them as `PB_USER_ID` and `PB_BOX_KEY`. If the relay won't give back the box's old ID (another box has it, or its key is lost), the installer gets a new one. Printer Buddy no longer makes up an ID itself, and photos shared to improve the AI are sent with the key. When the tunnel can't run, the reason (from the relay, that Remote access isn't finished, or that cloudflared won't start) is passed to the Share window, and it waits 10 minutes before trying again. The tunnel reads Remote access and the box ID the same way the app does, so quotes or upper case in `printer-buddy.env` don't stop it. A share link from outside uses only the box ID the relay registered; until there is one, making a share link says Remote access isn't finished instead of giving a link that won't work. The installer no longer installs cloudflared or a root `cloudflared` service, and the register code prompt is gone: turning Remote access on just registers the box's tunnel with its key. On the next installer run, the old root `cloudflared` service is removed, but only if its token is this box's own tunnel token (checked against the relay with the box's key), and the old root camera streamer files in `/usr/local/lib/print-buddy-streamer` are deleted. *Why:* the share tunnel was a root service Printer Buddy couldn't control or remove, every box held a relay slot forever, and anyone could share tunnels or photos under any made-up ID.

Lines changed:
- `app/core/tunnel.py` — 1–218 new: the tunnel supervisor (downloads cloudflared and checks its sha256, gets the token from the relay, runs and restarts it, releases it after 3 days without a share link, keeps the reason when it can't run)
- `app/core/store.py` — 135–138 add `active_share_count`
- `app/main.py` — 46 import `Tunnel`; 82 create it; 1008 `share_user_id` no longer makes up an ID; 1011–1028 add `registered_id` and `share_domain`, outside share links use only the registered ID; 1047–1048 making a share link fails while Remote access isn't finished; 1059 start the tunnel straight away when a share link is made; 1068 the share list says why the tunnel can't run; 1773, 1777 start and stop it with the app
- `app/ai/collect.py` — 293 send the box key with each photo
- `README.md` — 33 note that Docker is broken: it gets no box ID
- `install.sh` — 316 get the box ID on install; 320 run `legacy_cleanup` on install; 336 and on update; 337 get the box ID on update; 395–422 `tunnel_state` follows Printer Buddy's tunnel, add `root_tunnel_token` and `legacy_cleanup` (root cloudflared service, old streamer files); 443–471 `user_id` gets the ID and key from the relay (a new one if the old ID is refused), add `box_api`; 469 (×21) remove `install_cloudflared` and `start_tunnel`; 477–478 send the box key; 488–494, 496 `auto_tunnel` registers the tunnel with the box key, no register code; 500, 502 `remove_tunnel` stops Printer Buddy's tunnel instead of the root service

################################end of entry################################

################################2026-11-24 sterling m ai/photos################################

## AI photos: only kept while sharing is on, with a set number to keep

No AI photos are saved while "Send my labelled photos to the Printer Buddy project" is off: no print snapshots (10/50/90% or failed), no alert photos and no "Save for AI…" (which now says to turn sharing on). While it's on, the newest `ai_keep` photos are kept (a new AI setting, a whole number from 10 to 500, default 500) instead of a fixed 500. Only records that still hold a photo count toward `ai_keep`, so records already sent (photo deleted after upload) can't push out unsent photos; sent records are capped separately at the newest `ai_keep`, trimmed after each photo is sent. Saving a new `ai_keep` trims to it straight away, even with sharing off; otherwise photos saved before are left until they're deleted. *Why:* photos piled up on the server even with sharing off, when nothing used them.

Lines changed:
- `app/ai/collect.py` — 147–149 `add()` saves nothing while sharing is off and says why; 164, 169–175 public `trim()` keeps the newest `ai_keep` records with a photo and, separately, the newest `ai_keep` records without one (falls back to 500); 217 `wants_print_snapshot()` takes no print snapshots while sharing is off; 304 trim after each photo is sent
- `app/ai/detector.py` — 26 add `ai_keep: 500` to the AI settings defaults
- `app/main.py` — 485–488 `ai_settings` accepts `ai_keep` as a whole number from 10 to 500; 490–491 trim the AI photos when `ai_keep` is saved

################################end of entry################################

################################2026-11-24 sterling m mmu/lane-actions################################

## MMU: pass through the lane and gate state the per-lane actions need

The MMU view now includes, for AFC lanes, the separate `load` and `prep` flags, the mapped tool (`map`) and the runout lane (`runout`); for Happy Hare, `filament_pos` and each unit's `crossload` flag. *Why:* the web UI's new per-lane menu greys actions out the way Fluidd and Mainsail do, which needs these fields.

Lines changed:
- `app/printers/moonraker.py` — 50 subscribe to `filament_pos` in `MMU_FIELDS`; 844 add each unit's `crossload`; 846 add `filament_pos` to the Happy Hare view; 873–874 add `load`, `prep`, `map` and `runout` to each AFC lane

################################end of entry################################

################################2026-11-24 sterling m docs/readme-website################################

## README: link the website and docs

The README now links the new website and the docs site under its title. *Why:* neither printerbuddy.ca nor docs.printerbuddy.ca was linked from the repo.

Lines changed:
- `README.md` — 5 add the Website and Docs links

################################end of entry################################

################################2026-11-23 sterling m cameras/warm-snapshot################################

## Faster snapshots for RTSP/HLS cameras on the overview

A snapshot from a convert/HLS camera (one with no direct snapshot URL) now comes from the already-running go2rtc stream instead of cold-connecting to the camera for every frame, so the multi-printer overview's thumbnails update quickly instead of choppily. *Why:* `frame.jpeg` was fetched against the raw source each poll, restarting the pull every time (seconds per frame); pulling from the warm stream returns the latest decoded frame at once.

Lines changed:
- `app/main.py` — 315–318 ensure the go2rtc stream for the camera and pull the frame from it (falls back to the raw source if the stream can't be started)

################################end of entry################################

################################2026-11-23 sterling m mmu/afc-lane-extruder################################

## AFC: report each lane's extruder and tool-loaded state

The AFC filament view now passes through each lane's `extruder` (which nozzle the lane feeds) and `tool_loaded` flag, so the web UI can tell which filament is loaded into which nozzle on a multi-nozzle toolchanger (e.g. to colour that nozzle's flame). *Why:* the view only reported one overall active slot, so per-nozzle state was invisible.

Lines changed:
- `app/printers/moonraker.py` — 870 add `extruder` and `tool_loaded` (from the AFC lane status) to each `afc_view` gate
################################2026-11-21 sterling m mmu/grams################################

## MMU: report the grams left per AFC lane

The AFC filament view now includes each lane's weight in grams, so the slot card can show grams next to the percent. *Why:* the UI only had a percent; the lane's `weight` was already read, just not passed through.

Lines changed:
- `app/printers/moonraker.py` — 870 add `grams` (rounded lane weight) to each AFC gate

################################end of entry################################

################################2026-11-21 sterling m mmu/loaded################################

## MMU: detect the loaded filament on AFC Lite and H2-series Bambu

The "Loaded" line and active slot now work on two setups that showed "Loaded: Nothing" even mid-print: paxx12's AFC-Lite stub (Snapmaker U1) and Bambu H2-series printers (H2C/H2D/H2S/H3C). *Why:* AFC Lite hardcodes `current_load` to None and reports the active lane in `current_lane`; and the H2-series moved the loaded tray out of `ams.tray_now` into the per-nozzle `device.extruder.info[].snow` (unit `snow>>8`, slot `snow&0xFF`; active nozzle `(extruder.state>>4)&0xF`).

Lines changed:
- `app/printers/moonraker.py` — 860 `afc_view` falls back to `current_lane` when `current_load` is empty
- `bambu-convert/bambu_convert/printer.py` — 354–369 add `_active_tray` (H2: active tray from the active nozzle's `snow`, else `ams.tray_now`); 376, 506 read the loaded tray through it

################################end of entry################################

################################2026-11-21 sterling m cameras/webrtc-cors################################

## WebRTC: play it live by proxying the handshake through Printer Buddy

A WebRTC camera now connects instead of dropping to snapshots: the signalling runs browser → Printer Buddy → camera (same-origin), because the camera sends no CORS header and Printer Buddy runs on a different host than the printer. The video still flows browser ↔ camera directly on the LAN. *Why:* the browser blocked the cross-origin offer (`Access-Control-Allow-Origin` missing, preflight 501), so the handshake never completed.

Lines changed:
- `app/core/net.py` — 120–124 add `http_request` (forward any method)
- `app/main.py` — 28 import `urlencode`/`urljoin`/`urlsplit`; 33–34 import `WebSocketRoute`/`WebSocket`; 39 import `http_request` and the client `WebSocket`; 373–381 `_webrtc_base` resolves the camera's signalling URL server-side; 383–417 `webrtc_signal` proxies camera-streamer POST + MediaMTX WHEP and rewrites the WHEP session `Location`; 419–463 `webrtc_ws` proxies the go2rtc signalling WebSocket; 1837–1839 register the three routes

################################end of entry################################

################################2026-11-21 sterling m cameras################################

## Live video for every camera type over a share link

RTSP, HLS and snapshot cameras now go live over a share link, not just MJPEG: Printer Buddy carries its own go2rtc and a static ffmpeg (fetched into `data/streamer-bin` on first use, no root) and converts them to MJPEG it can relay. *Why:* only MJPEG could cross the tunnel before, and the converter was tied to the "advanced" streamer tier.

Lines changed:
- `app/core/camera.py` — 1–172 new: a go2rtc supervisor that downloads go2rtc + a static ffmpeg, runs (or reuses) go2rtc on 127.0.0.1:1984, and exposes `available`/`ensure`/`stream_name`/`mjpeg_url`/`frame_url`
- `app/core/net.py` — 115–119 add `http_put` (go2rtc's stream API needs PUT)
- `app/printers/moonraker.py` — 618 `_snap_cams` also keeps stream-only cameras; 642–643 `snapshot_url` goes through `_abs`; 646, 648 `_abs` allows `rtsp://`; 660–664, 667–671 `cam_mode` classifies mjpeg/hls/convert/snapshot; 680–685 `source_url`; 687–691 `cam_mode_at`; 700, 703 `cams_info` reports `mode`/`live`; 768 `has_webcam` from `_snap_cams`
- `app/main.py` — 45 import the go2rtc helper; 296–297, 335–336 take the client once; 313–321 snapshot falls back to go2rtc `frame.jpeg` for convert/hls; 343–352 `live_stream` converts convert/hls to MJPEG via go2rtc; 1652 stop go2rtc on shutdown

## Snapmaker U1 stock-firmware camera

A stock U1 lists no webcam; Printer Buddy now shows one, serving `/server/files/camera/monitor.jpg` and keeping it fresh with a `camera.start_monitor` websocket call while something is viewing it. *Why:* stock firmware exposes no MJPEG/RTSP, only that still, which goes stale without a periodic wake.

Lines changed:
- `app/printers/moonraker.py` — 117 add `_cam_woke`; 619–623 inject a "Camera" at `monitor.jpg` when a U1 (`has_materials`) lists none; 626–636 `wake_camera` sends `camera.start_monitor` over the websocket, capped to once per 30s
- `app/main.py` — 301–302 wake before fetching a snapshot
- `app/printers/manager.py` — 343–344 wake before a notify/AI snapshot

## Live WebRTC flag for the UI

A WebRTC camera is marked so the web UI can play it live on the LAN. *Why:* the UI needs the camera's service and source URL to run the handshake (the player itself is in the web UI repo).

Lines changed:
- `app/printers/moonraker.py` — 665–666 `cam_mode` adds the `webrtc` case; 704 `cams_info` adds `service` and `src`

################################end of entry################################

################################2026-11-20 sterling m security/streamer/ai################################

## Security: origin/host guard, mask notify secrets, keep share chat/flags on the box

Stops other websites from driving the API through your browser, stops saved secrets going to the browser, keeps share chat and flags on the box, locks down on-disk secrets, and closes a chat-spam bypass. *Why:* a page you opened elsewhere could send commands or read your settings; the notify page returned your SMTP password and tokens; a viewer's chat/flag text (e.g. `@everyone`) reached your Discord; `printer-buddy.env`/`data/` were world-readable; and the chat rate limit keyed on a browser-chosen id.

Lines changed:
- `app/main.py` — 16, 24 add `ipaddress`/`socket`; 948 (×33) remove `chat_alert`/`CHAT_ALERTS`; 974, 990 remove its calls; 996 (×4) remove the `alert` setting; 1001 change `chat_settings` return; 1522–1525 add `NOTIFY_SECRETS`/`HIDDEN`; 1527–1530 change `get_notify_settings` to mask; 1536–1538 add the save-time skip; 1652–1706 add `SiteGuard`/`_host_name`; 1786 change app to `TunnelGuard(SiteGuard(_app))`. (44, 77, 789–795, 805–814, 1628, 1630 are the streamer hooks below.)
- `app/core/chat.py` — 187 (×6) remove old order; 193–197 add the per-printer cap before the block check in `post`; 213–218 same in `flag`
- `printer-buddy.env.example` — 15–18 add the `PB_ALLOWED_HOSTS` note
- `README.md` — 58 add the `PB_ALLOWED_HOSTS` row

## Streamer: run under Printer Buddy, replace root helper with restart.sh

The camera streamer now runs as a Printer Buddy subprocess instead of a root systemd service, and the root helper is a tiny `restart.sh`. *Why:* the camera no longer needs a root service, and what runs as root is now three fixed commands that never need updating.

Lines changed:
- `app/core/streamer.py` — 1–104 (new) the streamer supervisor
- `tools/restart.sh` — 1–19 (new) the only root script: restart / reboot / shutdown
- `tools/root.sh` — removed (76 lines)
- `app/main.py` — 44, 77 add the streamer import and instance; 789–795 change `system_list` to show it; 805–814 add start/stop/restart; 1628, 1630 add start/stop in the lifespan
- `app/core/updater.py` — 21, 43 change the note and `HELPERS`; 213 (×8) remove `root()`; 247–294 add `fetch_stream_bins`; 297 (×2), 309 (×4) remove the old root/asvc lines; 307, 313 (×1), 315–316 change `ensure_streamer`/`ensure_packages` off root
- `app/core/components.py` — 222–224 trim `SERVICES`/`SYSTEM_JOBS` to reboot/shutdown
- `install.sh` — 25 `HELPER`→restart.sh; 74 chmod 600 env; 265–266 install restart.sh + remove root.sh; 276–296 add `camera_setup`; 323 chmod 700 data; 330, 596 run `camera_setup`; 345 add it to update; 371–372 uninstall cleanup; 380 chmod 700 backups

## AI: scene baseline, early-layer rules, heavy tiling, auto-pause after repeat high checks

Each failure is scored against what the scene scored at the start of the print, early-layer rules decide which failures count when, heavy mode scores overlapping tiles, and an alert only auto-pauses if it keeps showing. *Why:* it alerted on things always in view (lights, reflections), paused on single false spikes, and scored the whole picture so a small print read weakly.

Lines changed:
- `app/ai/detector.py` — 36–41 add the thresholds; 159–160 add `TILES`; 224 add layer tracking; 267 add `pause_pending`; 272 record the layer; 291 clear the pending pause on pause/stop; 306–340 add `_score` and `_from_start`; 416–438 score through them; 443, 445, 448 (×4), 450–451 rework the alert decision; 457–471 add the 3-of-5 auto-pause; 479–484 add early-layer gating
- `app/ai/collect.py` — 29 remove "crack" from the labels; 138–139 clearer too-big-photo error
- `app/printers/manager.py` — 263–265 add an `again` flag for the post-alert pause; 277 don't save that photo twice

################################end of entry################################