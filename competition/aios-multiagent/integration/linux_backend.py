"""Start ThreshCore as an unprivileged WSL user; credentials stay outside Git."""
import json
import os
from pathlib import Path
import subprocess
import signal
import sys
import time

base = Path("/home/dministrator/threshcore-g0")
pid_file = base / "backend.pid"
if pid_file.exists():
    pid = int(pid_file.read_text())
    cmdline = Path(f"/proc/{pid}/cmdline")
    if cmdline.exists() and str(base/"award-log.jar").encode() in cmdline.read_bytes():
        if "--stop" not in sys.argv:
            raise SystemExit("Linux integration backend is already running")
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not cmdline.exists() or not cmdline.read_bytes():
                break
            time.sleep(0.1)
        if cmdline.exists() and str(base/"award-log.jar").encode() in cmdline.read_bytes():
            os.kill(pid, signal.SIGKILL)
            time.sleep(0.2)
        print("Stopped owned Linux integration backend")
        raise SystemExit(0)
if "--stop" in sys.argv:
    raise SystemExit(0)
settings = json.loads((base/"credentials.json").read_text())
env = os.environ.copy()
env.update(DB_URL="jdbc:mariadb://127.0.0.1:3306/threshcore_g0?useUnicode=true&characterEncoding=utf8",
           DB_USERNAME="threshcore_g0", DB_PASSWORD=settings["db_password"],
           DB_DRIVER="org.mariadb.jdbc.Driver", OPS_CONFIRM_HMAC_KEY=settings["confirm_hmac"],
           AI_API_KEY="unused-local-integration", AI_BASE_URL="http://127.0.0.1:9")
args = ["java", "-Xms256m", "-Xmx1024m", "-Dfile.encoding=UTF-8", "-jar", str(base/"award-log.jar"),
        "--server.address=127.0.0.1", "--server.port=8088", "--app.management.enabled=false",
        "--spring.flyway.enabled=true", "--ops.patrol.enabled=false", "--ops.auto-remediation.enabled=false",
        "--agent.autonomous.enabled=false", "--knowledge.enabled=false", "--knowledge.seed-on-startup=false",
        "--log.collector.enabled=false", "--agent.min-privilege.enabled=false",
        "--spring.ai.retry.max-attempts=1",
        f"--agent.paths.read-prefixes={base}/fixtures,/var/log",
        f"--agent.paths.clean-roots={base}/fixtures/temp", f"--agent.paths.log-cleanup-roots={base}/fixtures/logs",
        f"--agent.recycle.root={base}/recycle", "--ops.pep.confirm-ttl-ms=5000",
        "--agent.security.confirmation-ttl-ms=5000"]
with (base/"logs/backend.log").open("ab") as log:
    child = subprocess.Popen(args, cwd=base, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
(base/"backend.pid").write_text(str(child.pid))
print(json.dumps({"pid": child.pid, "endpoint": "http://127.0.0.1:8088/award-log", "os": "Linux"}))
