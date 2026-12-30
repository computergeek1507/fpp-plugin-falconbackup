# fpp-plugin-falconbackup

**Controller Backup** for FPP 9.x and 10.x. Backs up the configuration of:

- Falcon V4 and V5 controllers
- Genius controllers (Experience Lights)
- FPP systems, this one included: channel inputs and outputs only

It also reaches controllers behind another FPP. A follow-on from [ControllerBackup](https://github.com/computergeek1507/ControllerBackup). It only reads, and does not restore. Python 3 standard library: nothing to pip install, nothing to compile.

## Web page

**Status/Control → Controller Backup → Back up all.** It finds everything and saves each one. A new dated file is only added when the configuration has changed; otherwise the newest file is refreshed.

## Where it looks

- Controllers and FPP systems this FPP has discovered, and devices on its **Proxies** page.
- The controllers those FPP systems have discovered, and the devices on their Proxies pages.
- Anything found before, including with **Add by address**.

## Controllers behind another FPP

If this player can't reach a controller itself, it is read through the other FPP's proxy, `http://<fpp>/proxy/<controller>/`. **The controller has to be on that FPP's Proxies page.** If that FPP knows about a controller that isn't, the plugin says so and gives the address of the page. It never changes the proxy list.

If the other FPP has a UI password, it can't be backed up and its lists can't be read. Add the controllers behind it by address, with that FPP's address in *Behind FPP*.

Devices are recognised by their own ID or MAC address, so each is listed once even if it can be reached several ways, and two controllers with the same IP behind different FPPs are kept apart.

## The files

In `media/plugindata/fpp-plugin-falconbackup/backups/`, one folder per device.

| Device | What is saved |
|---|---|
| Falcon V4/V5 | `C` status and settings, `I` inputs, `S` string ports, and the replies to the `SC` and `IP` queries as `SC` and `P`. Same keys as ControllerBackup |
| Genius | `/api/config`, as ControllerBackup saves it |
| FPP | Whichever of these it has, in one file: `ci-universes` (inputs), `co-bbbStrings` or `co-pixelStrings` (pixel strings), `co-other` (other outputs), `channeloutputs` (LED panels) |

If a Falcon refuses `SC` or `IP`, the rest is still saved and the backup is marked *Partial*. If anything else fails, nothing is saved.

Shift register capes (`BBShiftString`) keep their strings in `co-bbbStrings`, so they are included. E1.31/DDP/ArtNet and PWM outputs are not saved, the same as ControllerBackup. For a full backup of an FPP, use its own **Backup** page.

**Download latest (zip)** names the files as ControllerBackup does, with `_inputs`, `_out_pixels`, `_out_serials` and `_out_panels` as separate files for an FPP.

A Falcon may report its WiFi password, and it is then in the backup. Anyone who can open this FPP's web pages can download the backups.

Uninstalling the plugin leaves the backups in place.

## Command line

```bash
cd /home/fpp/media/plugins/fpp-plugin-falconbackup/scripts
./falconbackup.py           # find and back up all
./falconbackup.py --find    # only find
```

Exit code: `0` all backed up, `1` something was not, `2` it could not run.

## API

Under `/api/plugin/fpp-plugin-falconbackup/`:

| Method | Endpoint | |
|---|---|---|
| GET | `status` | progress, devices and backups |
| POST | `run` | `{"action":"backup"}`, `{"action":"backup","id":"..."}` or `{"action":"find"}` |
| POST | `add` | `{"ip":"10.0.0.5","via":"192.168.1.20"}` |
| POST | `remove` | `{"id":"..."}` also deletes its backups |
| POST | `delete` | `{"id":"...","file":"..."}` |
| GET | `download` | `?id=...&file=...` |
| GET | `latest.zip` | newest backup of every device |
