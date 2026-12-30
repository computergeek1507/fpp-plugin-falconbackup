# fpp-plugin-falconbackup

Backs up the configuration of Falcon V4 and V5 controllers from FPP 9.x and 10.x, including controllers behind other FPP systems. A follow-on from [ControllerBackup](https://github.com/computergeek1507/ControllerBackup).

It only reads from the controllers, and it does not restore. Python 3 standard library: nothing to pip install, nothing to compile.

## Web page

**Status/Control → Falcon Backup → Back up all.** It finds the controllers and saves each one. A new dated file is only added when the configuration has changed; otherwise the newest file is refreshed.

## Where it looks

- Falcons that FPP has discovered, and devices on this FPP's **Proxies** page.
- The same two lists on every other FPP system in MultiSync.
- Controllers found before, including any found with **Add by address**.

## Controllers behind another FPP

If this player can't reach a controller itself, it is read through the other FPP's proxy, `http://<fpp>/proxy/<controller>/api`. **The controller has to be on that FPP's Proxies page.** If that FPP knows about a Falcon that isn't, the plugin says so and links to the page. It never changes the other FPP.

If the other FPP has a UI password, its lists can't be read. Add the controller by address, with that FPP's address in *Behind FPP*.

A controller is recognised by its MAC address, so it is only listed once even if it can be reached several ways, and two controllers with the same IP behind different FPPs are kept apart.

## The files

In `media/plugindata/fpp-plugin-falconbackup/backups/`, as JSON with the same keys as ControllerBackup:

| Key | API query | |
|---|---|---|
| `C` | `ST` | status and settings |
| `I` | `IN` | inputs |
| `S` | `SP` | string ports |
| `SC` | `SC` | |
| `P` | `IP` | |

If a controller refuses `SC` or `IP`, the rest is still saved and the backup is marked *Partial*. If `ST`, `IN` or `SP` fails, nothing is saved.

A backup may hold the controller's WiFi name and password. Uninstalling the plugin leaves the backups in place.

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
| GET | `status` | progress, controllers and backups |
| POST | `run` | `{"action":"backup"}`, `{"action":"backup","id":"..."}` or `{"action":"find"}` |
| POST | `add` | `{"ip":"10.0.0.5","via":"192.168.1.20"}` |
| POST | `remove` | `{"id":"..."}` also deletes its backups |
| POST | `delete` | `{"id":"...","file":"..."}` |
| GET | `download` | `?id=...&file=...` |
| GET | `latest.zip` | newest backup of every controller |
