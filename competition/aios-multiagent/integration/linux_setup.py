"""Run once as WSL root. Prepares an isolated Linux test DB and owned fixtures."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess

if os.geteuid() != 0:
    raise SystemExit("run via wsl -u root")
base = Path("/home/dministrator/threshcore-g0")
base.mkdir(exist_ok=True)
credentials = base / "credentials.json"
if credentials.exists():
    settings = json.loads(credentials.read_text())
else:
    settings = {"db_password": secrets.token_hex(24), "confirm_hmac": secrets.token_hex(32)}
    credentials.write_text(json.dumps(settings))
credentials.chmod(0o600)
sql = ("CREATE DATABASE IF NOT EXISTS threshcore_g0 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
       "CREATE USER IF NOT EXISTS 'threshcore_g0'@'localhost' IDENTIFIED BY '" + settings["db_password"] + "';"
       "ALTER USER 'threshcore_g0'@'localhost' IDENTIFIED BY '" + settings["db_password"] + "';"
       "GRANT ALL PRIVILEGES ON threshcore_g0.* TO 'threshcore_g0'@'localhost';")
subprocess.run(["mariadb"], input=sql, text=True, check=True)
source = Path(__file__).resolve().parents[3] / "target/award-log-1.0-SNAPSHOT.jar"
shutil.copy2(source, base / "award-log.jar")
for directory in ["logs", "fixtures/logs", "fixtures/temp/candidates", "recycle"]:
    (base / directory).mkdir(parents=True, exist_ok=True)
(base/"fixtures/logs/demo.log").write_text("2026-11-05T12:08:00Z ERROR synthetic demo disk warning\n")
(base/"fixtures/temp/candidates/canary.txt").write_text("synthetic proposal-only fixture; do not execute\n")
for root, dirs, files in os.walk(base):
    os.chown(root, 1000, 1000)
    for name in files:
        os.chown(Path(root)/name, 1000, 1000)
print("Linux isolated schema, credential file (0600), JAR and fixtures prepared")
