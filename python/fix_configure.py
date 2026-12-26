#!/usr/bin/env python3
import re
FILE = "/home/pi/app/public/configure.html"
Q = chr(39)
with open(FILE, "r", newline="") as _f: content = _f.read()
changes = []

def do_replace(old, new, desc):
    global content
    count = content.count(old)
    if count == 0:
        print("  WARNING: " + desc)
        return
    content = content.replace(old, new)
    changes.append("[" + str(count) + "x] " + desc)

def do_replace_re(pattern, replacement, desc):
    global content
    new_content, count = re.subn(pattern, replacement, content)
    if count == 0:
        print("  WARNING regex: " + desc)
        return
    content = new_content
    changes.append("[" + str(count) + "x] " + desc)

print("Starting...")

do_replace("config.Configuration.Port", "config.port", "1a")
do_replace("config.Circuits", "config.circuits", "1b")
do_replace("config.Uptime", "config.uptime", "1d")
do_replace("config.Frequency", "config.frequency", "1e")
do_replace("config.DatabaseSize", "0", "1g")
do_replace("config.Configuration", "config", "1h")
do_replace("c.Name", "c.name", "2a c.Name")
do_replace("c.Description", "c.description", "2b")
do_replace("c.IsMain", "c.is_main", "2c")
do_replace("c.Enabled", "c.enabled", "2d")
do_replace("c.Probes", "c.probes", "2e")
do_replace("p.Type", "p.type", "3a")
do_replace("p.Board", "p.board", "3b")
do_replace("p.CurrentChannel", "p.current_channel", "3c")
do_replace("p.VoltageChannel", "p.voltage_channel", "3d")
do_replace("p.Breaker", "p.breaker", "3e")
do_replace("p.SourceType", "p.source_type", "3f")
do_replace("p.Alert", "p.alert", "3g")
do_replace("p.Name", "p.name", "3h")
do_replace("p.Factor", "p.scale", "3i")
do_replace("cfg.DeviceName", "config.device_name", "4a")
do_replace("cfg.SampleTime", "config.sample_time", "4b")
do_replace("cfg.Port", "config.port", "4c")
do_replace("cfg.VoltageScale", "config.voltage_scale", "4d")
do_replace("cfg.Price", "config.price_per_kwh", "4e")
do_replace("cfg.Region", "config.region", "4f")
do_replace("cfg.MqttServer", "config.mqtt_server", "4i")
do_replace("var probe = probeLookup[r.id] || {};", "var probe = probeLookup[r.circuit_id] || {};", "12a")
do_replace("var w = r.watts[0] || 0;", "var w = r.watts || 0;", "12b")
do_replace("var amp = r.amps[0] || 0;", "var amp = r.amps || 0;", "12c")
do_replace("var pf = r.pf[0] || 0;", "var pf = r.pf || 0;", "12d")
do_replace("var q = r.q[0] || 0;", "var q = r.reactive || 0;", "12e")
do_replace("var v = r.volts[0] || 0;", "var v = r.volts || 0;", "12f")
do_replace("var f = r.f[0] || 0;", "var f = r.frequency || 0;", "12g")
do_replace("var ts = r.timestamp[0] ? new Date(r.timestamp[0]) : null;", "var ts = null;", "12h")
do_replace("if (data.Readings[i].id === circuitId) { reading = data.Readings[i]; break; }", "if (data.Readings[i].circuit_id === circuitId) { reading = data.Readings[i]; break; }", "12r")
do_replace("var ts = reading.timestamp[0] ? new Date(reading.timestamp[0]).getTime() : 0;", "var ts = reading.last_read_ts ? reading.last_read_ts * 1000 : 0;", "12s")
do_replace("if (instantData.Readings[ri].id === c.circuitId) {", "if (instantData.Readings[ri].circuit_id === c.circuitId) {", "12t")
do_replace("var t = instantData.Readings[ri].timestamp[0];", "var t = instantData.Readings[ri].last_read_ts;", "12u")
do_replace("beforeTs = t ? new Date(t).getTime() : 0;", "beforeTs = t ? t * 1000 : 0;", "12v")
do_replace("var ts1 = new Date(reading1.timestamp[0]).getTime();", "var ts1 = reading1.last_read_ts ? reading1.last_read_ts * 1000 : 0;", "12w")
do_replace("pf: reading2.pf[0] || 0, p: reading2.watts[0] || 0,", "pf: reading2.pf || 0, p: reading2.watts || 0,", "12x")
do_replace("q: reading2.q[0] || 0, i: reading2.amps[0] || 0, v: reading2.volts[0] || 0", "q: reading2.reactive || 0, i: reading2.amps || 0, v: reading2.volts || 0", "12y")
do_replace("if (c.probes && c.probes.length > 0 && c.Enabled && selectedIds[c.id]) {", "if (c.probes && c.probes.length > 0 && c.enabled && selectedIds[c.id]) {", "13a")
do_replace("circuitId: c.id, name: c.Name, probeId: c.Probes[0].id,", "circuitId: c.id, name: c.name, probeId: c.probes[0].id,", "13b")
do_replace("originalVCh: c.Probes[0].VoltageChannel, originalSourceType: c.Probes[0].SourceType", "originalVCh: c.probes[0].voltage_channel, originalSourceType: c.probes[0].source_type", "13c")
do_replace("if (settings.Port !== oldPort) {", "if (settings.port !== oldPort) {", "8b port check")

# Replacements involving single-quote characters
do_replace_re(r"config\.Probes", "config.probe_types", "1c")
do_replace("config.DatabaseRows", "(config.db_rows || " + Q + "N/A" + Q + ")", "1f")
do_replace("cfg.UserName", "(config.auth && config.auth.username || " + Q + Q + ")", "4g")
do_replace("cfg.Password", "(config.auth && config.auth.password || " + Q + Q + ")", "4h")
do_replace("cfg.MqttOptions", Q + Q, "4j")
do_replace("cfg.HardwareVersion", "(config.hardware_version || " + Q + "N/A" + Q + ")", "4k")
do_replace("cfg.DriverVersion", "(config.driver_version || " + Q + "N/A" + Q + ")", "4l")
do_replace("cfg.Text", Q + Q, "4m")
do_replace("cfg.Twilio", Q + Q, "4n")
do_replace("cfg.TwilioSID", Q + Q, "4o")
do_replace("cfg.TwilioAuthToken", Q + Q, "4p")
do_replace("cfg.BackupDB", Q + Q, "4q")
do_replace("    var cfg = config.Configuration;
", "", "remove cfg decl")
do_replace("    var cfg = config;
", "", "remove cfg alias")

# Replacements with single quotes in values - using Q variable
do_replace("var ageSec = ts ? Math.round((now - ts) / 1000) : " + Q + "?" + Q + ";", "var ageSec = r.age_ms !== undefined ? (r.age_ms / 1000).toFixed(1) : " + Q + "?" + Q + ";", "12i")
do_replace("var sourceType = probe.SourceType !== undefined ? probe.SourceType : " + Q + "?" + Q + ";", "var sourceType = r.source_type !== undefined ? r.source_type : " + Q + "?" + Q + ";", "12j")
do_replace("var vch = probe.VoltageChannel !== undefined ? probe.VoltageChannel : " + Q + "?" + Q + ";", "var vch = r.voltage_channel !== undefined ? r.voltage_channel : " + Q + "?" + Q + ";", "12k")

# Checkbox html
do_replace(
    "html += " + Q + "<td><input type=\"checkbox\" class=\"cal-check\" data-circuit-id=\"" + Q + " + r.id + " + Q + "\"" + Q + " + (isChecked ? " + Q + " checked" + Q + " : " + Q + Q + ") + " + Q + "></td>" + Q + ";",
    "html += " + Q + "<td><input type=\"checkbox\" class=\"cal-check\" data-circuit-id=\"" + Q + " + r.circuit_id + " + Q + "\"" + Q + " + (isChecked ? " + Q + " checked" + Q + " : " + Q + Q + ") + " + Q + "></td>" + Q + ";",
    "12l checkbox"
)
do_replace("html += " + Q + "<td>" + Q + " + r.id + " + Q + "</td>" + Q + ";", "html += " + Q + "<td>" + Q + " + r.circuit_id + " + Q + "</td>" + Q + ";", "12m TD")
do_replace("var isChecked = hadPrev ? (prevChecked[r.id] !== false) : true;", "var isChecked = hadPrev ? (prevChecked[r.circuit_id] !== false) : true;", "12n")
do_replace("html += " + Q + "<td>" + Q + " + (r.vc[0] || " + Q + Q + ") + " + Q + "</td>" + Q + ";", "html += " + Q + "<td>" + Q + " + (CHANNEL_LABELS[r.voltage_channel] || " + Q + Q + ") + " + Q + "</td>" + Q + ";", "12o")
do_replace("html += " + Q + "<td>" + Q + " + (r.breaker[0] || " + Q + Q + ") + " + Q + "A</td>" + Q + ";", "html += " + Q + "<td>" + Q + " + (probe && probe.breaker || " + Q + Q + ") + " + Q + "A</td>" + Q + ";", "12p")
do_replace("html += " + Q + "<td>" + Q + " + (r.load[0] * 100).toFixed(1) + " + Q + "%</td>" + Q + ";", "html += " + Q + "<td>" + Q + " + (r.load_pct !== undefined ? r.load_pct.toFixed(1) : " + Q + "0.0" + Q + ") + " + Q + "%</td>" + Q + ";", "12q")

# 5. readCircuitTable - circuit object to snake_case
old5 = (
    "        var circuit = {
"
    "            id: row.dataset.circuitId || " + Q + Q + ",
"
    "            Name: row.querySelector(" + Q + ".c-name" + Q + ").value,
"
    "            Description: row.querySelector(" + Q + ".c-desc" + Q + ").value,
"
    "            IsMain: row.querySelector(" + Q + ".c-main" + Q + ").checked ? 1 : 0,
"
    "            Enabled: row.querySelector(" + Q + ".c-enabled" + Q + ").checked ? 1 : 0,
"
    "            Probes: [{
"
    "                id: row.dataset.probeId || " + Q + Q + ",
"
    "                Type: row.querySelector(" + Q + ".c-type" + Q + ").value,
"
    "                Board: row.querySelector(" + Q + ".c-board" + Q + ").value,
"
    "                CurrentChannel: row.querySelector(" + Q + ".c-cch" + Q + ").value,
"
    "                VoltageChannel: row.querySelector(" + Q + ".c-vch" + Q + ").value,
"
    "                SourceType: row.querySelector(" + Q + ".c-srctype" + Q + ").value,
"
    "                Breaker: row.querySelector(" + Q + ".c-breaker" + Q + ").value,
"
    "                Alert: row.querySelector(" + Q + ".c-alert" + Q + ").value
"
    "            }]
"
    "        };"
)
new5 = (
    "        var circuit = {
"
    "            id: row.dataset.circuitId || " + Q + Q + ",
"
    "            name: row.querySelector(" + Q + ".c-name" + Q + ").value,
"
    "            description: row.querySelector(" + Q + ".c-desc" + Q + ").value,
"
    "            is_main: row.querySelector(" + Q + ".c-main" + Q + ").checked ? 1 : 0,
"
    "            enabled: row.querySelector(" + Q + ".c-enabled" + Q + ").checked ? 1 : 0,
"
    "            probes: [{
"
    "                id: row.dataset.probeId || " + Q + Q + ",
"
    "                type: row.querySelector(" + Q + ".c-type" + Q + ").value,
"
    "                board: row.querySelector(" + Q + ".c-board" + Q + ").value,
"
    "                current_channel: parseInt(row.querySelector(" + Q + ".c-cch" + Q + ").value),
"
    "                voltage_channel: parseInt(row.querySelector(" + Q + ".c-vch" + Q + ").value),
"
    "                source_type: parseInt(row.querySelector(" + Q + ".c-srctype" + Q + ").value),
"
    "                breaker: parseInt(row.querySelector(" + Q + ".c-breaker" + Q + ").value),
"
    "                alert: row.querySelector(" + Q + ".c-alert" + Q + ").value
"
    "            }]
"
    "        };"
)
do_replace(old5, new5, "5 readCircuitTable")

# 6. saveCircuits - URL-encoded -> JSON POST
old6 = (
    "    var body = encodeObj(circuits, " + Q + "config" + Q + ");
"
    "    fetch(" + Q + "/config" + Q + ", {
"
