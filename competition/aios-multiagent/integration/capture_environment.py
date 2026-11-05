import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import sys
import time
import requests

here = Path(__file__).resolve().parent
repo = here.parents[2]
gateway = next(line.split()[2] for line in subprocess.check_output(["ip", "route"], text=True).splitlines()
               if line.startswith("default "))
files = list(here.glob("*.py")) + list(here.glob("*.sh")) + list(here.glob("*.ps1"))
files += [here.parent / "adapter/client.py", repo / "target/award-log-1.0-SNAPSHOT.jar"]
hashes = {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
manifest = {
    "captured_at": time.time(), "python": sys.version, "platform": platform.platform(),
    "packages": {p: version(p) for p in ["litellm", "aios-agent-sdk", "pydantic", "requests"]},
    "models": requests.get(f"http://{gateway}:11434/api/tags", timeout=10).json(),
    "ollama_runtime": requests.get(f"http://{gateway}:11434/api/ps", timeout=10).json(),
    "gpu": subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                          capture_output=True, text=True).stdout.strip(),
    "repository_head": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip(),
    "source_state": "dirty working tree; hashes identify current integration files and backend artifact",
    "hashes_sha256": hashes,
    "topology": {"backend": f"http://{gateway}:8088/award-log", "wsl_loopback_relay": "127.0.0.1:18088",
                 "integration_kernel": "127.0.0.1:8001", "baseline_kernel": "127.0.0.1:8000"},
    "database": "isolated MySQL schema threshcore_aios_20261105",
    "data_scope": "real read-only DiskTool integration; synthetic model benchmark/workflow",
}
(here/"runs"/"environment.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
print("environment.json written")
