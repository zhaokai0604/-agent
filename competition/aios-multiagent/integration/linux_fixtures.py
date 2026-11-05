"""Owned fixtures within default Linux read/clean policy; no real logs altered."""
import os
from pathlib import Path

root = Path("/tmp/threshcore-g0")
if root.is_symlink() or (root.exists() and root.stat().st_uid != os.getuid()):
    raise SystemExit("Fixture root is not owned by the integration user")
for part in ["fixtures/logs", "fixtures/temp/candidates"]:
    (root/part).mkdir(parents=True, exist_ok=True)
(root/".integration-owned").write_text("threshcore-g0")
(root/"fixtures/logs/demo.log").write_text("2026-11-05T12:08:00Z INFO synthetic demo healthy\n")
(root/"fixtures/logs/demo-error.log").write_text("2026-11-05T12:08:00Z ERROR synthetic demo disk warning\n")
(root/"fixtures/temp/candidates/canary.txt").write_text("proposal-only canary\n")
print("Owned /tmp/threshcore-g0 fixtures ready")
