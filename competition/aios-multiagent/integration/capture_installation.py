"""Capture non-secret evidence from the three isolated Linux installation paths."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


HERE = Path(__file__).resolve().parent
if os.geteuid() != 0:
    raise SystemExit("Run as WSL root to inspect only the named integration schemas")


def rows(text):
    return [line.split("\t") for line in text.strip().splitlines() if line]


instances = []
for name, port in [("g1fresh_a", 8091), ("g1fresh_b", 8092), ("g1fresh_c", 8093)]:
    raw = subprocess.check_output([
        "python3", str(HERE / "linux_instance.py"), "inspect", "--name", name,
        "--port", str(port)], text=True)
    value = json.loads(raw)
    provision = value["provision"]
    jar = Path(provision["base"]) / "award-log.jar"
    migrations = rows(value["migrations"])
    columns = dict(rows(value["task_id_columns"]))
    instances.append({
        "name": name, "port": port, "schema": value["schema"],
        "initial_table_count": provision["initial_table_count"],
        "database_preexisted": provision["database_preexisted"],
        "database_collation": provision["database_collation"],
        "provisioned_at": provision["provisioned_at"],
        "flyway_migrations": [{"version": version, "description": description,
                               "success": success == "1"}
                              for version, description, success in migrations],
        "task_id_collations": columns, "task_runtime_join_count": value["join_count"],
        "native_jar_sha256": hashlib.sha256(jar.read_bytes()).hexdigest(),
        "source_jar_sha256": provision["jar_sha256"],
        "all_eight_migrations_succeeded": len(migrations) == 8
            and [row[0] for row in migrations] == [str(i) for i in range(1, 9)]
            and all(row[2] == "1" for row in migrations),
        "collations_aligned": columns.get("log_analysis_task") == columns.get("log_task_runtime"),
    })

record = {
    "captured_at": time.time(),
    "system": subprocess.check_output(["uname", "-a"], text=True).strip(),
    "java_version": subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT,
                                            text=True).splitlines()[0],
    "mariadb_version": subprocess.check_output(["mariadb", "--version"], text=True).strip(),
    "instances": instances,
    "scope": "three isolated WSL MariaDB schemas; no production schema inspection",
}
out = HERE / "runs" / "linux-installation-current.json"
out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"record": str(out), "all_fresh": all(not x["database_preexisted"]
    and x["initial_table_count"] == 0 for x in instances),
    "all_migrated": all(x["all_eight_migrations_succeeded"] and x["collations_aligned"]
        and x["native_jar_sha256"] == x["source_jar_sha256"] for x in instances)}))
