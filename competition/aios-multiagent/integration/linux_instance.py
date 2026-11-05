"""Provision/start a named isolated Linux instance; never drops databases or uses production config."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import signal
import subprocess
import time

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=["provision", "start", "stop", "inspect"])
parser.add_argument("--name", required=True)
parser.add_argument("--port", type=int, default=8091)
parser.add_argument("--fresh", action="store_true")
parser.add_argument("--collation", choices=["utf8mb4_unicode_ci", "utf8mb4_bin"], default="utf8mb4_unicode_ci")
parser.add_argument("--flyway-target", type=int, choices=[7], default=None,
                     help="migration verification only: temporarily stop at version 7")
args = parser.parse_args()
if not re.fullmatch(r"[a-z][a-z0-9_]{0,23}", args.name) or not 8091 <= args.port <= 8099:
    raise SystemExit("Use a named integration instance and port 8091..8099")
owner = pwd.getpwnam("dministrator")
base = Path(owner.pw_dir) / ("threshcore-" + args.name)
fixtures = Path("/tmp") / ("threshcore-" + args.name)
schema = "threshcore_" + args.name
dbuser = "tc_" + args.name
settings_path = base / "credentials.json"
if base.is_symlink() or fixtures.is_symlink():
    raise SystemExit("Integration roots must not be symlinks")

def sql(query):
    return subprocess.check_output(["mariadb", "--batch", "--skip-column-names"], input=query, text=True)

def owned_pid():
    path = base / "backend.pid"
    if path.exists():
        pid = int(path.read_text())
        command = Path(f"/proc/{pid}/cmdline")
        if command.exists() and str(base / "award-log.jar").encode() in command.read_bytes():
            return pid
    return None

if args.action == "provision":
    if os.geteuid() != 0:
        raise SystemExit("Provision requires WSL root; runtime must use the normal owner")
    exists = sql(f"SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{schema}';").strip() != "0"
    if args.fresh and (exists or base.exists() or fixtures.exists()):
        raise SystemExit("--fresh requires a new database, runtime directory and fixture directory")
    if owned_pid():
        raise SystemExit("Stop the owned instance before replacing its JAR")
    base.mkdir(exist_ok=True, mode=0o700)
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {
        "db_password": secrets.token_hex(24), "confirm_hmac": secrets.token_hex(32)}
    settings.update(schema=schema, dbuser=dbuser, port=args.port, fixtures=str(fixtures))
    settings_path.write_text(json.dumps(settings))
    settings_path.chmod(0o600)
    sql(f"CREATE DATABASE IF NOT EXISTS {schema} CHARACTER SET utf8mb4 COLLATE {args.collation};"
        f"CREATE USER IF NOT EXISTS '{dbuser}'@'localhost' IDENTIFIED BY '{settings['db_password']}';"
        f"ALTER USER '{dbuser}'@'localhost' IDENTIFIED BY '{settings['db_password']}';"
        f"GRANT ALL PRIVILEGES ON {schema}.* TO '{dbuser}'@'localhost';")
    source = Path(__file__).resolve().parents[3] / "target/award-log-g1.jar"
    shutil.copy2(source, base / "award-log.jar")
    for directory in [base/"logs", base/"config", base/"recycle", fixtures/"logs", fixtures/"temp"]:
        directory.mkdir(parents=True, exist_ok=True)
    (fixtures/".integration-owned").write_text(args.name)
    (fixtures/"logs/anomaly.log").write_text("2026-11-05 21:00:00 demo ERROR disk full request failed\n")
    (fixtures/"logs/healthy.log").write_text("2026-11-05 21:01:00 demo INFO heartbeat healthy\n")
    policy = {"platform": "linux", "readPrefixes": [str(fixtures), str(base/"logs")],
              "cleanRoots": [str(fixtures/"temp")], "logCleanupRoots": [str(fixtures/"logs")],
              "serviceRestartAllowlist": ["threshcore-demo-never-started"]}
    # Use the supported persisted policy source instead of fighting startup reconciliation with CLI flags.
    (base/"config/agent-path-policy-overrides.json").write_text(json.dumps(policy))
    (base/"config/system-config-overrides.json").write_text(json.dumps({
        "pathPolicy": policy, "collector": {"fileRoot": str(fixtures/"logs")},
        "runtime": {"autoRemediationEnabled": False, "dryRunGlobal": True,
                    "patrolInspectRoots": [str(fixtures)]},
        "ai": {"baseUrl": "http://127.0.0.1:19090"}}))
    manifest = {"name": args.name, "schema": schema, "database_preexisted": exists,
                "initial_table_count": int(sql(f"SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='{schema}';")),
                "database_collation": args.collation, "port": args.port, "base": str(base),
                "fixtures": str(fixtures), "jar_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "policy_source": str(base/"config/agent-path-policy-overrides.json"), "provisioned_at": time.time()}
    (base/"provision.json").write_text(json.dumps(manifest, indent=2))
    for top in [base, fixtures]:
        for directory, dirs, files in os.walk(top):
            os.chown(directory, owner.pw_uid, owner.pw_gid)
            for name in files:
                os.chown(Path(directory)/name, owner.pw_uid, owner.pw_gid)
    print(json.dumps(manifest))
elif args.action == "inspect":
    if os.geteuid() != 0:
        raise SystemExit("Inspection requires local DB administrator")
    print(json.dumps({"schema": schema,
        "migrations": sql(f"SELECT version,description,success FROM {schema}.flyway_schema_history ORDER BY installed_rank;"),
        "task_id_columns": sql(f"SELECT TABLE_NAME,COLLATION_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='{schema}' AND TABLE_NAME IN ('log_task_runtime','log_analysis_task') AND COLUMN_NAME='task_id';"),
        "join_count": int(sql(f"SELECT COUNT(*) FROM {schema}.log_analysis_task t LEFT JOIN {schema}.log_task_runtime r ON t.task_id=r.task_id;")),
        "provision": json.loads((base/"provision.json").read_text())}))
else:
    if os.geteuid() != owner.pw_uid:
        raise SystemExit("Run start/stop as dministrator, never root")
    pid = owned_pid()
    if args.action == "stop":
        if pid:
            os.kill(pid, signal.SIGTERM)
            for _ in range(100):
                if not owned_pid():
                    break
                time.sleep(0.1)
            if owned_pid() == pid:
                os.kill(pid, signal.SIGKILL)
        print("Owned instance stopped")
    else:
        if pid:
            raise SystemExit("Owned instance already running")
        settings = json.loads(settings_path.read_text())
        env = os.environ.copy()
        env.update(DB_URL=f"jdbc:mariadb://127.0.0.1:3306/{schema}?useUnicode=true&characterEncoding=utf8",
            DB_USERNAME=dbuser, DB_PASSWORD=settings["db_password"], DB_DRIVER="org.mariadb.jdbc.Driver",
            OPS_CONFIRM_HMAC_KEY=settings["confirm_hmac"], AWARD_CONFIG_DIR=str(base/"config"),
            AI_API_KEY="unused-boundary-probe", AI_BASE_URL="http://127.0.0.1:19090")
        command = ["java", "-Xms128m", "-Xmx768m", "-Dfile.encoding=UTF-8", "-jar", str(base/"award-log.jar"),
            "--server.address=127.0.0.1", f"--server.port={settings['port']}", "--app.management.enabled=false",
            "--ops.patrol.enabled=false", "--ops.auto-remediation.enabled=false", "--agent.autonomous.enabled=false",
            "--knowledge.enabled=false", "--knowledge.seed-on-startup=false", "--log.collector.enabled=false",
            "--agent.min-privilege.enabled=false", "--spring.ai.retry.max-attempts=1",
            "--ops.dry-run.global=true", f"--agent.recycle.root={base}/recycle"]
        if args.flyway_target is not None:
            command.append(f"--spring.flyway.target={args.flyway_target}")
        with (base/"logs/backend.log").open("ab") as log:
            child = subprocess.Popen(command, cwd=base, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (base/"backend.pid").write_text(str(child.pid))
        print(json.dumps({"pid": child.pid, "base_url": f"http://127.0.0.1:{settings['port']}/award-log"}))
