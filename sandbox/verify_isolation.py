"""Read-only S0 Docker inspection. Never prints environment values."""
import json
import subprocess

def inspect(kind, name):
    return json.loads(subprocess.check_output(["docker", kind, "inspect", name]))[0]

c = inspect("container", "threathunter-lab")
n = inspect("network", "threathunter-lab-control")
v = inspect("volume", "threathunter-lab-state")
h = c["HostConfig"]
checks = {
    "non_root": c["Config"]["User"] == "10001:10001",
    "read_only": h["ReadonlyRootfs"],
    "cap_drop_all": "ALL" in h["CapDrop"],
    "no_new_privileges": "no-new-privileges:true" in h["SecurityOpt"],
    "no_ports": not h["PortBindings"] and not c["NetworkSettings"]["Ports"],
    "only_lab_network": set(c["NetworkSettings"]["Networks"]) == {"threathunter-lab-control"},
    "internal_network": n["Internal"],
    "only_lab_member": {x["Name"] for x in n["Containers"].values()} == {"threathunter-lab"},
    "only_state_volume": len(c["Mounts"]) == 1 and c["Mounts"][0]["Type"] == "volume" and c["Mounts"][0]["Name"] == v["Name"] and c["Mounts"][0]["Destination"] == "/state",
    "resource_limits": h["Memory"] == 134217728 and h["NanoCpus"] == 250000000 and h["PidsLimit"] == 32,
    "tmpfs": "/tmp" in h["Tmpfs"],
    "no_credentials": {e.split("=", 1)[0] for e in c["Config"]["Env"]} <= {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED"},
}
checks["health_probe"] = subprocess.run(["docker", "exec", "threathunter-lab", "python", "-c", "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:8090/health',timeout=2).status==200"], capture_output=True).returncode == 0
print(json.dumps({"stage": "S0", "checks": checks, "network_members": [x["Name"] for x in n["Containers"].values()], "management_api": False, "database_started": False}, indent=2))
raise SystemExit(0 if all(checks.values()) else 1)
