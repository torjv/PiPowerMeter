#!/usr/bin/env python3
"""
migrate_config.py -- Convert old Node.js config export to new config.json format.

Usage:
    python3 migrate_config.py old_export.json config.json

The old export JSON comes from configure.html > Export on the Node.js system.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def migrate(src: Path, dst: Path) -> None:
    with open(src) as f:
        old = json.load(f)

    probe_types = [
        {"name": pt.get("Type", pt.get("name", "")),
         "scale": float(pt.get("Scale", pt.get("scale", 1.0)))}
        for pt in old.get("Probes", old.get("probe_types", []))
        if pt.get("Type") or pt.get("name")
    ]
    if not probe_types:
        probe_types = [
            {"name": "SCT-006", "scale": 40.0},
            {"name": "SCT-013", "scale": 100.0},
        ]

    circuits = []
    for c in old.get("Circuits", old.get("circuits", [])):
        probes = []
        for p in c.get("Probes", c.get("probes", [])):
            probes.append({
                "id": p.get("id", p.get("Id", 1)),
                "type": p.get("Type", p.get("type", "")),
                "board": p.get("Board", p.get("board", 0)),
                "current_channel": p.get("CurrentChannel", p.get("current_channel", 0)),
                "voltage_channel": p.get("VoltageChannel", p.get("voltage_channel", 3)),
                "breaker": p.get("Breaker", p.get("breaker", 16)),
                "source_type": p.get("SourceType", p.get("source_type", 0)),
                "alert": p.get("Alert", p.get("alert", "")),
            })
        circuits.append({
            "id": c.get("id", c.get("Id", 1)),
            "name": c.get("Name", c.get("name", "")),
            "description": c.get("Description", c.get("description", "")),
            "enabled": bool(c.get("Enabled", c.get("enabled", True))),
            "is_main": bool(c.get("IsMain", c.get("is_main", False))),
            "probes": probes,
        })

    cfg = old.get("Config", {})
    new = {
        "port": int(cfg.get("Port", 3000)),
        "device_name": cfg.get("DeviceName", ""),
        "sample_time": int(cfg.get("SampleTime", 1)),
        "voltage_scale": float(cfg.get("VoltageScale", 354)),
        "buffer_maxlen": 50000,
        "price_per_kwh": float(cfg.get("Price", 0.10)),
        "region": cfg.get("Region", "nb-NO"),
        "auth": {
            "username": cfg.get("UserName", ""),
            "password": cfg.get("Password", ""),
        },
        "timescaledb": {"dsn": "postgresql://user:pass@homeserver:5432/powermeter"},
        "mqtt": {"server": cfg.get("MqttServer", "")},
        "twilio": {
            "text": cfg.get("Text", ""),
            "account_sid": cfg.get("TwilioSID", ""),
            "auth_token": cfg.get("TwilioAuthToken", ""),
            "number": cfg.get("Twilio", ""),
        },
        "probe_types": probe_types,
        "circuits": circuits,
    }

    with open(dst, "w") as f:
        json.dump(new, f, indent=2)
        f.write("\n")
    print(f"Migrated {len(circuits)} circuits, {len(probe_types)} probe types -> {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python3 migrate_config.py <old_export.json> <config.json>")
        sys.exit(1)
    migrate(Path(sys.argv[1]), Path(sys.argv[2]))
