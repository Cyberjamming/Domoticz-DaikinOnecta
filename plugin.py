# Daikin Onecta cloud plugin for Domoticz
#
# Based on the MIT-licensed daikin-onecta-domoticz-bridge by VarletNL
# (https://github.com/VarletNL/daikin-onecta-domoticz-bridge).
"""
<plugin key="DaikinOnecta" name="Daikin Onecta (cloud)" author="Cyberjamming" version="1.0.0" wikilink="https://github.com/Cyberjamming/Domoticz-DaikinOnecta" externallink="https://developer.cloud.daikineurope.com/">
    <description>
        <h2>Daikin Onecta</h2>
        Control your Daikin units through the official Daikin Onecta cloud API.<br/>
        <ol>
          <li>Create an app for this plugin at developer.cloud.daikineurope.com (My Apps). Do not share its Client ID with another integration.</li>
          <li>Enter the Client ID, Client secret and Redirect URI below and click Add/Update.</li>
          <li>Open Setup - Log: it shows the login URL. Open it, sign in and click I agree.</li>
          <li>Paste the full address you land on (with ?code=...) into the 'Authorization' field and click Update within a few minutes; the code expires quickly.</li>
        </ol>
        Devices are created per unit: room temperature, outdoor temperature, setpoint, on/off, mode, fan speed and energy usage.
        Daikin allows 200 API calls per day; refreshing every 10 minutes uses 144 per day.
    </description>
    <params>
        <param field="Mode1" label="Client ID" width="320px" required="true" default=""/>
        <param field="Mode2" label="Client secret" width="320px" required="true" default="" password="true"/>
        <param field="Mode3" label="Redirect URI" width="320px" required="true" default=""/>
        <param field="Mode4" label="Authorization (paste the address with ?code=... here)" width="600px" required="false" default=""/>
        <param field="Mode5" label="Refresh every (minutes)" width="60px" required="true" default="10"/>
        <param field="Mode6" label="Debug" width="75px">
            <options>
                <option label="Off" value="0" default="true"/>
                <option label="On" value="1"/>
            </options>
        </param>
    </params>
</plugin>
"""
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import Domoticz

AUTH_URL = "https://idp.onecta.daikineurope.com/v1/oidc/authorize"
TOKEN_URL = "https://idp.onecta.daikineurope.com/v1/oidc/token"
API = "https://api.onecta.daikineurope.com/v1"
SCOPES = "openid onecta:basic.integration offline_access"

LEVEL_BY_MODE = {"auto": 10, "heating": 20, "cooling": 30, "dry": 40, "fanOnly": 50}
MODE_BY_LEVEL = {v: k for k, v in LEVEL_BY_MODE.items()}
MODE_NAMES = "Off|Auto|Heat|Cool|Dry|Fan"
FAN_NAMES = "Off|Auto|Quiet|1|2|3|4|5"
FAN_LEVELS = (10, 20, 30, 40, 50, 60, 70)

# Device slots per Daikin unit (Domoticz unit number = base + offset)
SLOT_TEMP, SLOT_OUTDOOR, SLOT_SETPOINT, SLOT_SWITCH, SLOT_MODE, SLOT_FAN, SLOT_ENERGY = range(1, 8)
SLOTS_PER_UNIT = 10
MIN_POLL_MIN = 5
HTTP_TIMEOUT = 15   # keep short so onStop can always end the worker thread


class OnectaError(Exception):
    def __init__(self, msg, status=None, retry_after=None):
        Exception.__init__(self, msg)
        self.status = status
        self.retry_after = retry_after


# --------------------------------------------------------------------------
# Pure helpers (no Domoticz)
# --------------------------------------------------------------------------

def code_from_pasted(text):
    text = (text or "").strip()
    if "code=" in text:
        q = urllib.parse.urlparse(text).query or text.split("?", 1)[-1]
        vals = urllib.parse.parse_qs(q).get("code")
        if vals:
            return vals[0]
    return text


def fan_level_from(current_mode, fixed_value):
    if current_mode == "auto":
        return 10
    if current_mode == "quiet":
        return 20
    if current_mode == "fixed":
        try:
            v = int(fixed_value)
        except (TypeError, ValueError):
            return None
        if 1 <= v <= 5:
            return 20 + v * 10
    return None


def fan_target_from_level(level):
    if level == 10:
        return "auto", None
    if level == 20:
        return "quiet", None
    if level in (30, 40, 50, 60, 70):
        return "fixed", level // 10 - 2
    return None


def effective_sp(ccv, mode):
    om = ccv.get("operationModes", {})
    for m in [mode, "heating", "cooling", "auto"] + list(om):
        sp = om.get(m, {}).get("setpoints", {}).get("roomTemperature", {})
        if sp.get("value") is not None:
            return sp.get("value"), m
    return None, mode


def energy_sum(cons):
    try:
        el = cons["value"]["electrical"]
        tot = 0.0
        for m in ("heating", "cooling"):
            for x in (el.get(m, {}) or {}).get("d", []) or []:
                if x is not None:
                    tot += float(x)
        return tot
    except Exception:
        return None


def parse_units(devices):
    units = []
    for g in devices:
        cc = next((m for m in g.get("managementPoints", [])
                   if m.get("managementPointType") == "climateControl"), None)
        if not cc:
            continue
        sensory = cc.get("sensoryData", {}).get("value", {})
        mode = cc.get("operationMode", {}).get("value")
        sp, sp_mode = effective_sp(cc.get("temperatureControl", {}).get("value", {}), mode)
        fom = cc.get("fanControl", {}).get("value", {}).get("operationModes", {})
        f_mode = fcm = ffv = None
        if fom:
            f_mode = mode if mode in fom else next(
                (m for m in ("heating", "cooling", "auto") if m in fom), next(iter(fom), None))
            fs = fom.get(f_mode, {}).get("fanSpeed", {})
            fcm = fs.get("currentMode", {}).get("value")
            ffv = fs.get("modes", {}).get("fixed", {}).get("value")
        units.append({
            "gid": g["id"],
            "name": cc.get("name", {}).get("value") or g["id"][:8],
            "embeddedId": cc.get("embeddedId", "climateControl"),
            "room": sensory.get("roomTemperature", {}).get("value"),
            "outdoor": sensory.get("outdoorTemperature", {}).get("value"),
            "on": cc.get("onOffMode", {}).get("value"),
            "mode": mode, "sp": sp, "sp_mode": sp_mode,
            "has_fan": bool(fom), "f_mode": f_mode,
            "fan_level": fan_level_from(fcm, ffv),
            "kwh": energy_sum(cc.get("consumptionData")),
        })
    return units


# --------------------------------------------------------------------------
# Onecta client (runs in the worker thread only)
# --------------------------------------------------------------------------

class Onecta:
    def __init__(self, store, client_id, client_secret, log):
        self.store = store
        self.client_id = client_id
        self.client_secret = client_secret
        self.log = log
        self.token = None
        self.token_exp = 0
        self.rate_day = None
        self.stop = threading.Event()

    def _token_post(self, fields):
        body = urllib.parse.urlencode(fields).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise OnectaError("Token request failed (HTTP %s): %s"
                              % (e.code, e.read()[:200].decode("utf-8", "replace")), e.code)

    def exchange_code(self, code, redirect_uri):
        d = self._token_post({"grant_type": "authorization_code", "client_id": self.client_id,
                              "client_secret": self.client_secret, "code": code,
                              "redirect_uri": redirect_uri})
        if not d.get("refresh_token"):
            raise OnectaError("No refresh token received: %s" % d)
        self.store.set("refresh_token", d["refresh_token"])
        if d.get("access_token"):
            self.token = d["access_token"]
            self.token_exp = time.time() + int(d.get("expires_in", 3600)) - 120

    def access_token(self):
        if self.token and time.time() < self.token_exp:
            return self.token
        rt = self.store.get("refresh_token")
        if not rt:
            raise OnectaError("Not authorized yet", 401)
        d = self._token_post({"grant_type": "refresh_token", "refresh_token": rt,
                              "client_id": self.client_id, "client_secret": self.client_secret})
        if "access_token" not in d:
            raise OnectaError("Token refresh failed: %s" % d)
        if d.get("refresh_token"):
            self.store.set("refresh_token", d["refresh_token"])  # Onecta rotates it
        self.token = d["access_token"]
        self.token_exp = time.time() + int(d.get("expires_in", 3600)) - 120
        return self.token

    def request(self, method, path, body=None, retry=True):
        if self.stop.is_set():
            raise OnectaError("stopping")
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer " + self.access_token()}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                self.rate_day = r.headers.get("X-RateLimit-Remaining-day", self.rate_day)
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry:
                self.token = None
                return self.request(method, path, body, retry=False)
            retry_after = e.headers.get("Retry-After") if e.headers else None
            raise OnectaError("Onecta %s %s: HTTP %s %s" % (
                method, path, e.code, e.read()[:150].decode("utf-8", "replace")), e.code, retry_after)

    def units(self):
        _, devices = self.request("GET", "/gateway-devices")
        return parse_units(devices or [])

    def patch(self, unit, characteristic, body):
        path = ("/gateway-devices/%s/management-points/%s/characteristics/%s"
                % (unit["gid"], unit["embeddedId"], characteristic))
        return self.request("PATCH", path, body)[0]

    def write(self, unit, kind, value):
        if kind == "power":
            st = self.patch(unit, "onOffMode", {"value": "on" if value else "off"})
            unit["on"] = "on" if value else "off"
        elif kind == "mode":
            st = self.patch(unit, "operationMode", {"value": value})
            unit["mode"] = value
        elif kind == "setpoint":
            value = round(float(value) * 2) / 2.0
            mode = unit.get("sp_mode") or unit.get("mode") or "auto"
            st = self.patch(unit, "temperatureControl", {
                "path": "/operationModes/%s/setpoints/roomTemperature" % mode, "value": value})
            unit["sp"] = value
        elif kind == "fan":
            cmode, fixed = fan_target_from_level(value)
            base = "/operationModes/%s/fanSpeed" % (unit.get("f_mode") or "heating")
            # currentMode=fixed first, then the value (otherwise ignored by the cloud)
            st = self.patch(unit, "fanControl", {"path": base + "/currentMode", "value": cmode})
            if cmode == "fixed":
                st = self.patch(unit, "fanControl", {"path": base + "/modes/fixed", "value": fixed})
            unit["fan_level"] = value
        else:
            raise OnectaError("Onbekende opdracht %s" % kind)
        return st


class Store:
    """Small JSON file in the plugin's home folder (refresh token + unit map)."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        try:
            with open(path) as f:
                self.data = json.load(f)
        except Exception:
            self.data = {}

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v):
        with self.lock:
            self.data[k] = v
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=1)
            os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# Plugin
# --------------------------------------------------------------------------

class BasePlugin:
    def __init__(self):
        self.jobs = queue.Queue()      # to worker
        self.results = queue.Queue()   # from worker, handled in onHeartbeat
        self.worker = None
        self.units = {}                # gid -> unit dict
        self.next_poll = 0
        self.poll_seconds = 600
        self.store = None
        self.api = None

    # ---- lifecycle ----
    def onStart(self):
        if Parameters["Mode6"] == "1":
            Domoticz.Debugging(1)
        try:
            self.poll_seconds = max(MIN_POLL_MIN, int(Parameters["Mode5"])) * 60
        except ValueError:
            self.poll_seconds = 600
        self.store = Store(os.path.join(Parameters["HomeFolder"], "daikin_onecta_state.json"))
        cid, secret = Parameters["Mode1"].strip(), Parameters["Mode2"].strip()
        redirect = Parameters["Mode3"].strip()
        self.api = Onecta(self.store, cid, secret, Domoticz.Log)
        Domoticz.Heartbeat(10)
        self.worker = threading.Thread(name="DaikinOnectaWorker", target=self.work)
        self.worker.start()

        pasted = Parameters["Mode4"].strip()
        if pasted:
            code = code_from_pasted(pasted)
            if code and code != self.store.get("used_code"):
                self.jobs.put(("auth", (code, redirect)))
        if not self.store.get("refresh_token") and not pasted:
            Domoticz.Error("Daikin Onecta: not linked yet. Open this URL, sign in and click I agree, "
                           "then paste the address you land on into the 'Authorization' field:")
            Domoticz.Error(AUTH_URL + "?" + urllib.parse.urlencode({
                "response_type": "code", "client_id": cid,
                "redirect_uri": redirect, "scope": SCOPES}))
        self.jobs.put(("poll", None))
        self.next_poll = time.time() + self.poll_seconds

    def onStop(self):
        # The Domoticz wiki requires all plugin threads to be ended in onStop,
        # otherwise Python can abort Domoticz.
        if self.api is not None:
            self.api.stop.set()
        self.jobs.put(None)
        if self.worker is not None:
            self.worker.join(timeout=3 * HTTP_TIMEOUT + 5)
            if self.worker.is_alive():
                Domoticz.Error("Daikin Onecta: worker thread did not stop in time")
            self.worker = None

    def onHeartbeat(self):
        while True:
            try:
                kind, payload = self.results.get_nowait()
            except queue.Empty:
                break
            if kind == "units":
                self.apply_units(payload)
            elif kind == "unit":
                self.apply_units([payload], partial=True)
            elif kind == "log":
                Domoticz.Log(payload)
            elif kind == "error":
                Domoticz.Error(payload)
        if time.time() >= self.next_poll:
            self.next_poll = time.time() + self.poll_seconds
            self.jobs.put(("poll", None))

    def onCommand(self, Unit, Command, Level, Hue):
        Domoticz.Debug("onCommand %s %s %s" % (Unit, Command, Level))
        gid = self.gid_for(Unit)
        unit = self.units.get(gid)
        if not unit:
            Domoticz.Error("No Daikin unit known for device %s (not refreshed yet?)" % Unit)
            return
        slot = Unit - self.base_for(gid)
        cmd = Command.strip().lower()
        if slot == SLOT_SWITCH:
            on = cmd == "on"
            self.jobs.put(("write", (gid, "power", on)))
            Devices[Unit].Update(nValue=1 if on else 0, sValue="On" if on else "Off")
        elif slot == SLOT_SETPOINT and cmd == "set level":
            self.jobs.put(("write", (gid, "setpoint", float(Level))))
            Devices[Unit].Update(nValue=0, sValue="%g" % float(Level))
        elif slot == SLOT_MODE and cmd == "set level" and int(Level) in MODE_BY_LEVEL:
            self.jobs.put(("write", (gid, "mode", MODE_BY_LEVEL[int(Level)])))
            Devices[Unit].Update(nValue=1, sValue=str(int(Level)))
        elif slot == SLOT_FAN and cmd == "set level" and int(Level) in FAN_LEVELS:
            self.jobs.put(("write", (gid, "fan", int(Level))))
            Devices[Unit].Update(nValue=1, sValue=str(int(Level)))

    # ---- worker thread: all network calls happen here ----
    def work(self):
        while True:
            job = self.jobs.get()
            if job is None or self.api.stop.is_set():
                return
            kind, arg = job
            try:
                if kind == "auth":
                    code, redirect = arg
                    self.api.exchange_code(code, redirect)
                    self.store.set("used_code", code)
                    self.results.put(("log", "Daikin Onecta: linked to your Daikin account. "
                                             "You can clear the 'Authorization' field now."))
                elif kind == "poll":
                    if not self.store.get("refresh_token"):
                        continue
                    units = self.api.units()
                    self.results.put(("units", units))
                    self.results.put(("log", "Daikin Onecta: %d unit(s) updated, %s API calls left today"
                                             % (len(units), self.api.rate_day or "?")))
                elif kind == "write":
                    gid, what, value = arg
                    unit = dict(self.units.get(gid) or {})
                    if not unit:
                        continue
                    st = self.api.write(unit, what, value)
                    self.results.put(("log", "Daikin Onecta: %s %s -> %s (HTTP %s)"
                                             % (unit["name"], what, value, st)))
                    self.results.put(("unit", unit))
                    if what == "mode":
                        # the setpoint belongs to the new mode: refresh soon
                        self.next_poll = min(self.next_poll, time.time() + 90)
            except OnectaError as e:
                if e.status == 429:
                    try:
                        wait = max(60, int(e.retry_after or 600))
                    except ValueError:
                        wait = 600
                    self.next_poll = time.time() + wait
                    self.results.put(("error", "Daikin Onecta: daily limit reached, waiting %d s" % wait))
                elif kind == "auth":
                    self.results.put(("error", "Daikin Onecta: linking failed (%s). The code is only valid for a few "
                                               "minutes: open the login URL again." % e))
                else:
                    self.results.put(("error", "Daikin Onecta: %s" % e))
            except Exception as e:
                self.results.put(("error", "Daikin Onecta: %s: %s" % (type(e).__name__, e)))

    # ---- devices ----
    def base_for(self, gid):
        bases = self.store.get("bases", {})
        if gid not in bases:
            used = set(bases.values())
            b = 0
            while b in used:
                b += SLOTS_PER_UNIT
            bases[gid] = b
            self.store.set("bases", bases)
        return bases[gid]

    def gid_for(self, unit_no):
        base = (unit_no - 1) // SLOTS_PER_UNIT * SLOTS_PER_UNIT
        for gid, b in self.store.get("bases", {}).items():
            if b == base:
                return gid
        return None

    def ensure(self, unit, slot, label, **kw):
        no = self.base_for(unit["gid"]) + slot
        if no > 255:
            return None
        if no not in Devices:
            Domoticz.Device(Name="%s %s" % (unit["name"], label), Unit=no, Used=1, **kw).Create()
            Domoticz.Log("Daikin Onecta: device created: %s %s" % (unit["name"], label))
        return Devices.get(no)

    @staticmethod
    def set_dev(dev, n, s):
        if dev is not None and (dev.nValue != n or dev.sValue != s):
            dev.Update(nValue=n, sValue=s)
        elif dev is not None:
            dev.Touch() if hasattr(dev, "Touch") else None

    def apply_units(self, units, partial=False):
        for u in units:
            self.units[u["gid"]] = u
            sel = {"LevelActions": "|" * MODE_NAMES.count("|"), "LevelNames": MODE_NAMES,
                   "LevelOffHidden": "true", "SelectorStyle": "0"}
            fan = {"LevelActions": "|" * FAN_NAMES.count("|"), "LevelNames": FAN_NAMES,
                   "LevelOffHidden": "true", "SelectorStyle": "0"}
            if u["room"] is not None:
                self.set_dev(self.ensure(u, SLOT_TEMP, "Temperature", TypeName="Temperature"),
                             0, "%.1f" % float(u["room"]))
            if u["outdoor"] is not None:
                self.set_dev(self.ensure(u, SLOT_OUTDOOR, "Outdoor", TypeName="Temperature"),
                             0, "%.1f" % float(u["outdoor"]))
            if u["sp"] is not None:
                self.set_dev(self.ensure(u, SLOT_SETPOINT, "Setpoint", Type=242, Subtype=1),
                             0, "%g" % float(u["sp"]))
            if u["on"] in ("on", "off"):
                on = u["on"] == "on"
                self.set_dev(self.ensure(u, SLOT_SWITCH, "Power", TypeName="Switch", Image=16),
                             1 if on else 0, "On" if on else "Off")
            if u["mode"] in LEVEL_BY_MODE:
                self.set_dev(self.ensure(u, SLOT_MODE, "Mode", TypeName="Selector Switch",
                                         Options=sel, Image=16),
                             1, str(LEVEL_BY_MODE[u["mode"]]))
            if u.get("has_fan") and u.get("fan_level"):
                self.set_dev(self.ensure(u, SLOT_FAN, "Fan", TypeName="Selector Switch",
                                         Options=fan, Image=7),
                             1, str(u["fan_level"]))
            if not partial and u.get("kwh") is not None:
                self.set_dev(self.ensure(u, SLOT_ENERGY, "Energy", Type=243, Subtype=29),
                             0, "0;%.0f" % self.energy_counter(u))

    def energy_counter(self, u):
        """Cumulative Wh. The Daikin array shifts over time; growth of its sum
        is added to our own counter, which never goes down."""
        som = self.store.get("kwh_som", {})
        cnt = self.store.get("kwh_counter", {})
        cur = float(u["kwh"])
        prev = som.get(u["gid"])
        counter = float(cnt.get(u["gid"], 0.0))
        if prev is not None and cur > prev + 0.0005:
            counter += cur - prev
        som[u["gid"]] = cur
        cnt[u["gid"]] = counter
        self.store.set("kwh_som", som)
        self.store.set("kwh_counter", cnt)
        return counter * 1000.0


_plugin = BasePlugin()


def onStart():
    _plugin.onStart()


def onStop():
    _plugin.onStop()


def onHeartbeat():
    _plugin.onHeartbeat()


def onCommand(Unit, Command, Level, Hue):
    _plugin.onCommand(Unit, Command, Level, Hue)
