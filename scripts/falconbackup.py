#!/usr/bin/env python3
"""
falconbackup.py - backs up the configuration of Falcon V4/V5 and Genius
controllers and FPP systems, on this network and behind other FPP systems.

    falconbackup.py                 find the controllers and back them all up
    falconbackup.py --find          only find them
    falconbackup.py --find --add 10.0.0.5 --via 192.168.1.20
                                    also try an address, here behind another FPP
    falconbackup.py --id ID         back up one that was found before

A controller on another FPP's private network is read through that FPP's own
proxy (http://<fpp>/proxy/<controller>/), so it must be on its Proxies page.

Falcon and Genius controllers are only read. An FPP system is asked to make one
of its own backups, which is copied here and then deleted from it.
Exit code: 0 all backed up, 1 something was not, 2 the run could not start.
Standard library only, so it runs on any FPP image without pip.
"""

import argparse
import concurrent.futures as cf
import http.client
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time

FIRST_NON_FPP_TYPE = 0x80       # MultiSyncSystemType: below this runs full FPP
GENIUS_TYPES = range(0xA0, 0xB0)
FALCON_OLD_TYPES = range(0x81, 0x88)    # F16v2 .. F48 (V3)
FALCON_TYPES = range(0x88, 0x90)        # F16v4, F48v4, F16v5, F48v5, F32v5
MAX_REPLY = 64 * 1024 * 1024
MAX_PAGES = 500
WORKERS = 16
HOST_OK = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$")

# Falcon: file key, API method, needed?  Same layout as the ControllerBackup app.
SECTIONS = (("C", "ST", True), ("I", "IN", True), ("S", "SP", True),
            ("SC", "SC", False), ("P", "IP", False))

# Live readings inside "C" (temperatures, voltages, fan, uptime, clock). They
# are saved, but a change in only these is not a new configuration.
LIVE = {"T1", "T2", "V1", "V2", "PT", "FN", "U", "DT", "TM"}


class Problem(Exception):
    def __init__(self, message, code=0):
        Exception.__init__(self, message)
        self.code = code


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def request(host, path, body=None, timeout=6, tries=2, method=None):
    """One HTTP request. Header and body go out together with the header names
    spelled the usual way, as small embedded servers can be fussy about both."""
    name, _, port = host.partition(":")
    method = method or ("GET" if body is None else "POST")
    head = "%s %s HTTP/1.1\r\nHost: %s\r\nAccept: */*\r\nConnection: close\r\n" % (
        method, path, host)
    data = b""
    if body is not None:
        data = body.encode("utf-8")
        head += "Content-Type: application/json\r\nContent-Length: %d\r\n" % len(data)
    for attempt in range(tries):
        try:
            with socket.create_connection((name, int(port or 80)), timeout) as s:
                s.sendall(head.encode("ascii") + b"\r\n" + data)
                r = http.client.HTTPResponse(s, method=method)
                r.begin()
                reply = r.read(MAX_REPLY + 1)
                r.close()
            if r.status != 200:
                raise Problem("HTTP error %d" % r.status, r.status)
            if len(reply) > MAX_REPLY:
                raise Problem("reply too large")
            return reply
        except (OSError, http.client.HTTPException) as e:
            if attempt + 1 == tries:
                raise Problem("no answer (%s)" % (str(e) or type(e).__name__))
            time.sleep(0.3)


def parse(reply):
    # Port names typed on the controller are not always valid UTF-8.
    try:
        text = reply.decode("utf-8")
    except UnicodeDecodeError:
        text = reply.decode("latin-1")
    try:
        return json.loads(text, strict=False)
    except ValueError:
        raise Problem("unexpected reply")


def fpp_get(host, path):
    try:
        return parse(request(host, path))
    except Problem as e:
        if e.code in (401, 403):
            raise Problem("it has a UI password set", e.code)
        raise


# --------------------------------------------------------------------------
# The kinds of device. Each has:
#   identify()    who it is: id, name, firmware; raises Problem if it is not one
#   read(info)    (configuration, the text to save or None, what was left out)
#   settled(c)    the configuration without what differs in every backup
# --------------------------------------------------------------------------

def join(whole, part):
    """Adds one page to what the pages before it held."""
    for k, v in part.items():
        if isinstance(v, list) and isinstance(whole.get(k), list):
            whole[k] += v
        else:
            whole[k] = v


class Device:
    def __init__(self, ip, via=""):
        self.ip, self.via = ip, via
        self.host = via or ip
        self.root = "/proxy/%s" % ip if via else ""

    def get(self, path, **how):
        return parse(request(self.host, self.root + path, **how))

    def make_id(self, own):
        """A file-safe id: the device's own, else where it is."""
        own = own or (self.via + "_" if self.via else "") + self.ip
        return re.sub(r"[^A-Za-z0-9.-]+", "-", own).strip("-.")[:80]

    @staticmethod
    def settled(config):
        return config


class Falcon(Device):
    label = "Falcon"

    def generation(self):
        """0x80 and up in status.xml's <p> is a V4 or V5. A plain GET, so it is
        safe to send to a device that could be anything. None: not a Falcon."""
        try:
            xml = request(self.host, self.root + "/status.xml", timeout=4, tries=1)
        except Problem as e:
            if 400 <= e.code < 500:
                return None
            raise
        m = re.search(rb"<p>\s*(\d{1,3})\s*</p>", xml)
        return int(m.group(1)) if m and b"<fv>" in xml else None

    def query(self, method):
        """Every page of one query; "F":1 marks the last."""
        whole, last = {}, None
        for page in range(MAX_PAGES):
            ask = '{"T":"Q","M":"%s","B":%d,"E":0,"I":0,"P":{}}' % (method, page)
            r = self.get("/api", body=ask)
            if not isinstance(r, dict) or "R" not in r:
                raise Problem("not a Falcon V4/V5 reply")
            if r["R"] != 200:
                raise Problem("controller answered %s to %s" % (r["R"], method))
            part = r.get("P")
            part = part if isinstance(part, dict) else {}
            if part and part == last:
                raise Problem("controller repeated a page of %s" % method)
            join(whole, part)
            if r.get("F", 1) == 1:
                return whole
            last = part
        raise Problem("too many pages of %s" % method)

    def identify(self):
        st = self.query("ST")
        if "N" not in st and "V" not in st:
            raise Problem("not a Falcon V4/V5 reply")
        mac = re.sub(r"[^0-9a-f]", "", str(st.get("C") or "").lower())
        return {"id": self.make_id(mac if len(mac) == 12 and mac.strip("0") else ""),
                "name": str(st.get("N") or self.ip), "firmware": str(st.get("V") or ""), "status": st}

    def read(self, info):
        config, skipped = {}, []
        for key, method, needed in SECTIONS:
            try:
                config[key] = info["status"] if method == "ST" else self.query(method)
                if method in ("IN", "SP") and not isinstance(config[key].get("A"), list):
                    raise Problem("no list in the reply to %s" % method)
            except Problem as e:
                if needed or not e.code and "no answer" in str(e):
                    raise
                config[key] = {}
                skipped.append("%s (%s)" % (method, e))
        return config, None, skipped

    @staticmethod
    def settled(config):
        c = config.get("C")
        return dict(config, C={k: v for k, v in c.items() if k not in LIVE} if isinstance(c, dict) else c)


class Genius(Device):
    label = "Genius"

    def optional(self, path):
        """{} if this firmware does not have it; Problem if it does not answer."""
        try:
            r = self.get(path)
        except Problem as e:
            if "no answer" in str(e) or e.code >= 500:
                raise
            return {}
        return r if isinstance(r, dict) else {}

    def identify(self):
        state = self.get("/api/state")
        system = state.get("system") if isinstance(state, dict) else None
        if not isinstance(system, dict) or not system.get("controller_model_name"):
            raise Problem("not a Genius reply")
        # Its own id on 1.x firmware, a MAC address on 2.x (same order as FPP).
        own = str(self.optional("/update/identity").get("id") or "")
        if not own:
            for net in (state.get("network"), None):
                if net is None:
                    net = self.optional("/api/current_state").get("network")
                macs = re.findall(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", json.dumps(net or {}).lower())
                macs = sorted(m for m in macs if m.strip("0:-"))
                if macs:
                    own = re.sub("[:-]", "", macs[0])
                    break
        config = self.config()
        return {"id": self.make_id("genius-" + own if own else ""),
                "name": str(config.get("system", {}).get("friendly_name") or self.ip),
                "firmware": "%s %s" % (system["controller_model_name"], system.get("firmware_version") or "")}

    def config(self):
        c = self.get("/api/config")
        if not isinstance(c, dict) or not isinstance(c.get("system"), dict):
            raise Problem("unexpected reply to /api/config")
        return c

    def read(self, info):
        return self.config(), None, []


class Fpp(Device):
    label = "FPP"
    OWN = "/api/backups/configuration"

    def identify(self):
        i = self.get("/api/system/info?simple=1", tries=1, timeout=8)
        if not isinstance(i, dict) or "HostName" not in i or "Version" not in i:
            raise Problem("not an FPP reply")
        return {"id": self.make_id("fpp-" + str(i["uuid"]) if i.get("uuid") else ""),
                "name": str(i["HostName"]), "firmware": "FPP %s" % i["Version"]}

    def read(self, info):
        """FPP's own full backup, byte for byte, so its Backup page can restore it."""
        ask = json.dumps({"backup_comment": "Copied by the Controller Backup plugin", "trigger_source": None})
        made = self.get(self.OWN, body=ask, timeout=180, tries=1)     # not twice: it makes a file
        file = os.path.basename(str(made.get("backup_file_path") or "")) if isinstance(made, dict) else ""
        if not made or not made.get("success") or not re.match(r"^[A-Za-z0-9_.-]+\.json$", file):
            raise Problem("FPP could not make its backup")
        path = self.OWN + "/JsonBackups/" + file
        try:
            raw = request(self.host, self.root + path, timeout=120)
            config = parse(raw)
            if not isinstance(config, dict) or "fpp_backup_version" not in config:
                raise Problem("FPP did not hand over its backup")
        finally:
            try:
                request(self.host, self.root + path, method="DELETE", timeout=30, tries=1)
            except Problem:
                pass        # FPP clears out old backups by itself
        return config, raw, []

    @staticmethod
    def settled(config):
        return {k: v for k, v in config.items()
                if k not in ("backup_comment", "backup_taken", "backup_trigger_source")}


KINDS = {"falcon": Falcon, "genius": Genius, "fpp": Fpp}


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------

def write_file(path, data):
    # Written aside and renamed, so nobody ever reads half a file.
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o664)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def write_json(path, data, **how):
    write_file(path, json.dumps(data, **how).encode("utf-8"))


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def save(folder, name, ip, config, raw, settled):
    """Returns (file name, was it a new one). An unchanged configuration only
    refreshes the newest file."""
    if raw is None:
        raw = json.dumps(config, indent=1, ensure_ascii=False).encode("utf-8")
    files = sorted((f for f in os.listdir(folder) if f.endswith(".json")),
                   key=lambda f: f[-20:]) if os.path.isdir(folder) else []
    if files and settled(read_json(os.path.join(folder, files[-1]), {})) == settled(config):
        write_file(os.path.join(folder, files[-1]), raw)
        return files[-1], False
    safe = re.sub(r"[^A-Za-z0-9-]+", "_", name).strip("_") or "Controller"
    file = "%s_%s_%s.json" % (safe[:60], re.sub(r"[^A-Za-z0-9]", "_", ip),
                              time.strftime("%Y%m%d-%H%M%S"))
    write_file(os.path.join(folder, file), raw)
    return file, True


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------

class Run:
    def __init__(self, data, port, action):
        self.dir = data
        self.local = "127.0.0.1:%d" % port
        self.known = read_json(data + "/controllers.json", {})
        for c in self.known.values():
            c.setdefault("kind", "falcon")
            c.setdefault("local", False)
        self.lock = threading.RLock()
        self.st = {"state": "running", "pid": os.getpid(), "action": action, "message": "",
                   "started": time.time(), "finished": None, "step": "Looking for controllers",
                   "done": 0, "total": 0, "notes": [], "fpps": []}
        self.write()

    def write(self):
        with self.lock:
            write_json(self.dir + "/status.json", self.st)

    def note(self, s):
        with self.lock:
            if s not in self.st["notes"]:
                self.st["notes"].append(s)

    def step(self, text, total):
        self.st.update(step=text, done=0, total=total)
        self.write()

    def each(self, work, items):
        """Runs work(item) for all items at once; results in the same order."""
        def one(item):
            try:
                return work(item)
            finally:
                with self.lock:
                    self.st["done"] += 1
                    self.write()
        with cf.ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(one, items))

    # -- finding ------------------------------------------------------------

    def listed(self, systems, where):
        """The controllers in a MultiSync list, as {address: kind}."""
        out = {}
        for s in systems:
            ip, kind = str(s.get("address") or ""), int(s.get("typeId") or 0)
            if not HOST_OK.match(ip):
                continue
            if kind in FALCON_TYPES:
                out[ip] = "falcon"
            elif kind in GENIUS_TYPES:
                out[ip] = "genius"
            elif kind in FALCON_OLD_TYPES:
                self.old(s.get("hostname") or ip, ip, where)
        return out

    def old(self, name, ip, where=""):
        self.note("%s%s is an older Falcon, not a V4 or V5, so it was skipped." % (
            ip if name == ip else "%s (%s)" % (name, ip), " behind " + where if where else ""))

    @staticmethod
    def systems(host):
        r = fpp_get(host, "/api/fppd/multiSyncSystems")
        s = r.get("systems") if isinstance(r, dict) else None
        if not isinstance(s, list):
            raise Problem("unexpected reply")
        return [x for x in s if isinstance(x, dict)]

    @staticmethod
    def proxies(host):
        r = fpp_get(host, "/api/proxies")
        return [str(p["host"]) for p in r if isinstance(p, dict) and HOST_OK.match(str(p.get("host")))] \
            if isinstance(r, list) else []

    def fpp_boxes(self, systems):
        """The other FPP systems, each once however many addresses it has."""
        me = next((s for s in systems if s.get("local")), {})
        boxes = {}
        for s in systems:
            ip = str(s.get("address") or "")
            if s.get("local") or int(s.get("typeId") or 0) not in range(1, FIRST_NON_FPP_TYPE) \
                    or not HOST_OK.match(ip):
                continue
            if s.get("uuid") and s.get("uuid") == me.get("uuid"):
                continue
            port = int(s.get("port") or 80)
            b = boxes.setdefault(s.get("uuid") or s.get("hostname") or ip,
                                 {"name": s.get("hostname") or ip, "hosts": []})
            b["hosts"].append(ip if port == 80 else "%s:%d" % (ip, port))
        return list(boxes.values())

    def ask_box(self, box):
        """Fills in what one remote FPP knows about."""
        box.update(host=box["hosts"][0], controllers={}, proxies=[], answers=False)
        err = None
        for host in box["hosts"]:
            try:
                box["proxies"] = self.proxies(host)
                box["host"], box["answers"], err = host, True, None
                break
            except Problem as e:
                err = err or e
        if err:
            self.note("FPP %s (%s) was not backed up or asked about its controllers: %s.%s" % (
                box["name"], box["host"], err,
                " Add the controllers behind it by address instead." if err.code in (401, 403) else ""))
            return
        try:
            box["controllers"] = self.listed(self.systems(box["host"]), box["name"])
        except Problem as e:
            self.note("fppd on %s did not answer (%s), so only its proxies were tried." % (box["name"], e))

    def look(self, route):
        """What is there? Returns (kind, info), or None. `kind` is what is
        expected: one of KINDS, "any" for typed in, or "" for no idea."""
        (via, ip), kind = route
        host = self.local if ip == "" else ip
        try:
            if kind in KINDS:
                return kind, KINDS[kind](host, via).identify()
            generation = Falcon(host, via).generation()
            if generation is not None and generation < 0x80:
                self.old(ip, ip, via)
                return None
            order = ["falcon"] if generation else ["genius", "fpp"] + (["falcon"] if kind == "any" else [])
        except Exception:
            return None
        for k in order:
            try:
                return k, KINDS[k](host, via).identify()
            except Problem as e:
                if "no answer" in str(e):
                    return None
            except Exception:       # some other device's idea of these pages
                pass
        return None

    def find(self, extra=None):
        """Updates self.known; returns {id: info} of what answered. `extra` is one
        more (via, ip) to try; if it answers it is remembered like the rest."""
        routes = {}         # (via, ip) -> kind, see look(). ip "" is this FPP.
        def want(via, ip, kind):
            routes[(via, ip)] = routes.get((via, ip)) or kind

        want("", "", "fpp")
        systems = []
        try:
            systems = self.systems(self.local)
        except Problem as e:
            self.note("Could not read this FPP's MultiSync list (%s), so other FPP systems "
                      "were not searched. Is fppd running?" % e)
        me = next((str(s.get("address")) for s in systems
                   if s.get("local") and HOST_OK.match(str(s.get("address")))), "127.0.0.1")
        for ip, kind in self.listed(systems, "").items():
            want("", ip, kind)

        boxes = self.fpp_boxes(systems)
        self.step("Asking the other FPP systems", len(boxes))
        self.each(self.ask_box, boxes)
        self.st["fpps"] = [{"name": b["name"], "host": b["host"]} for b in boxes]
        names = {b["host"]: b["name"] for b in boxes}
        unproxied = []
        for b in boxes:
            if b["answers"]:
                want("", b["host"], "fpp")
            for ip in b["proxies"]:
                want(b["host"], ip, b["controllers"].get(ip, ""))
            for ip in b["controllers"]:
                want("", ip, "")        # often it is simply on this network too
                if ip not in b["proxies"]:
                    unproxied.append((ip, b))
        for c in self.known.values():
            if not c.get("local"):
                want(c["via"], c["ip"], c["kind"])
        try:
            for ip in self.proxies(self.local):
                want("", ip, "")
        except Problem as e:
            self.note("Could not read this FPP's Proxies list: %s." % e)
        if extra:
            want(extra[0], extra[1], "any")

        order = sorted(routes.items())      # direct routes ("") come first
        self.step("Checking addresses", len(order))
        found, reached = {}, set()
        for ((via, ip), _), hit in zip(order, self.each(self.look, order)):
            if not hit:
                continue
            kind, info = hit
            reached.add((via, ip))
            if info["id"] not in found:
                found[info["id"]] = info
                self.remember(kind, info, ip or me, via, names.get(via), ip == "")

        for ip, b in unproxied:
            if not reached & {("", ip), (b["host"], ip)}:
                self.note("%s is behind FPP %s but is not on its Proxies page. Add it at "
                          "http://%s/proxies.php, then search again." % (ip, b["name"], b["host"]))
        if extra and extra not in reached:
            self.note("%s%s did not answer as a Falcon V4 or V5, Genius or FPP, so it was not added." % (
                extra[1], " behind " + extra[0] if extra[0] else ""))
        in_list = {(c["via"], c["ip"]) for c in self.known.values()}
        for (via, ip), kind in routes.items():
            if kind in KINDS and ip and not (in_list | reached) & {("", ip), (via, ip)}:
                self.note("%s%s is listed as a %s but did not answer." % (
                    ip, " behind " + names.get(via, via) if via else "", KINDS[kind].label))
        for cid, c in self.known.items():
            if cid not in found:
                c.update(online=False, result="error", message="Did not answer")
        self.write_known()
        return found

    def remember(self, kind, info, ip, via, via_name, local=False):
        c = self.known.setdefault(info["id"], {"id": info["id"], "result": "", "message": "", "checked": None})
        if not c.get("online", True):
            c.update(result="ok" if c["checked"] else "", message="Answering again")
        c.update(kind=kind, ip=ip, via=via, name=info["name"], firmware=info["firmware"], online=True,
                 local=local, via_name=(via_name or c.get("via_name") or via) if via else "")

    def write_known(self):
        write_json(self.dir + "/controllers.json", self.known, indent=1)

    # -- backing up ---------------------------------------------------------

    def backup(self, item):
        cid, info = item
        c = self.known[cid]
        try:
            d = KINDS[c["kind"]](self.local if c["local"] else c["ip"], c["via"])
            if info is None:
                info = d.identify()
                if info["id"] != cid:
                    raise Problem("a different device is at this address now; search again")
                self.remember(c["kind"], info, c["ip"], c["via"], None, c["local"])
            config, raw, skipped = d.read(info)
            file, new = save(os.path.join(self.dir, "backups", cid), c["name"], c["ip"], config, raw, d.settled)
            text = "Saved" if new else "No change since the last backup"
            if skipped:
                text += ", without " + ", ".join(skipped)
            c.update(online=True, checked=time.time(), result="warn" if skipped else "ok", message=text)
        except (Problem, OSError) as e:
            c.update(result="error", message="Not backed up: %s" % e)
        except Exception as e:      # one odd reply must not end the whole run
            c.update(result="error", message="Not backed up: %s: %s" % (type(e).__name__, e))
        return c

    def back_up(self, items):
        self.step("Backing up", len(items))
        out = self.each(self.backup, items)
        self.write_known()
        return out

    def finish(self, state, message=""):
        self.st.update(state=state, message=message, finished=time.time())
        self.write()


def main():
    p = argparse.ArgumentParser(description="Back up Falcon V4/V5 and Genius controllers and FPP systems.")
    p.add_argument("--find", action="store_true", help="only find controllers")
    p.add_argument("--id", help="back up only this controller, without searching")
    p.add_argument("--add", metavar="ADDRESS", help="also try this address")
    p.add_argument("--via", default="", metavar="FPP", help="address of the FPP that --add is behind")
    p.add_argument("--port", type=int, default=80, help="this FPP's web port")
    p.add_argument("--data", default="/home/fpp/media/plugindata/fpp-plugin-falconbackup")
    a = p.parse_args()
    if any(h and not HOST_OK.match(h) for h in (a.add, a.via)):
        p.error("not an address")
    os.makedirs(a.data, exist_ok=True)
    run = Run(a.data, a.port, "find" if a.find else "backup")
    try:
        if a.id:
            if a.id not in run.known:
                raise Problem("unknown controller " + a.id)
            done = run.back_up([(a.id, None)])
        else:
            found = run.find((a.via, a.add) if a.add else None)
            if not a.find:
                run.back_up(list(found.items()))
            done = list(run.known.values())
        run.finish("done")
    except Exception as e:
        run.finish("failed", str(e) or type(e).__name__)
        print("Failed: %s" % e, file=sys.stderr)
        return 2
    for c in done:
        print("%-7s %-20s %-15s %-22s %s" % (KINDS[c["kind"]].label, c["name"], c["ip"], "via " + c["via_name"] if c["via"] else "direct",
                                        c["message"] or "Found"))
    for n in run.st["notes"]:
        print("note: " + n)
    return 1 if any(c["result"] in ("error", "warn") for c in done) else 0


if __name__ == "__main__":
    sys.exit(main())
