#!/usr/bin/env python3
"""Root Helper 守护进程：Unix Socket 接收受限 root 命令并审计。

安全模型（务必保持）：
  1. 不经过 shell：命令用 shlex 拆成 argv，以 shell=False 执行，`; | & $() 反引号 > <` 都只是普通字符。
  2. 策略匹配按 token 精确比较，不再是字符串 startswith
     （旧实现下 "systemctl restart nginx; id" 能通过 "systemctl restart nginx" 前缀）。
  3. 策略条目默认必须完整相等；仅当条目最后一个 token 是 `*` 时才允许追加参数，
     且每个追加参数必须匹配 SAFE_ARG，并且不得命中 DENY_ARGS（find -exec 等）。
  4. 固定 PATH、限制输入长度、socket 创建即 0660，每次请求写审计日志。
"""
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import syslog
from pathlib import Path

POLICY_FILE = os.environ.get("ROOT_HELPER_POLICY", "/etc/award-agent/root-helper-policy.json")
SOCKET_PATH = os.environ.get("ROOT_HELPER_SOCKET", "/var/run/award-root-helper.sock")

MAX_COMMAND_BYTES = 4096
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# 通配追加的参数：不含空白与任何 shell/重定向元字符（即便不走 shell，也保持严格）
SAFE_ARG = re.compile(r"^[A-Za-z0-9_./@:+,=-]+$")
# 即使策略写了 `*`，下列参数也一律拒绝（可执行任意命令或写文件的选项）
DENY_ARGS = {
    "-exec", "-execdir", "-ok", "-okdir", "-delete",
    "-fprint", "-fprint0", "-fprintf", "-fls",
    "--exec", "--output", "-o", "--pager", "--editor",
}

DEFAULT_POLICY = {
    "allowed_patterns": [
        "systemctl restart nginx",
        "systemctl reload nginx",
        "resolvectl flush-caches",
    ]
}


def audit(msg: str) -> None:
    try:
        syslog.openlog("award-root-helper", syslog.LOG_PID, syslog.LOG_AUTH)
        syslog.syslog(syslog.LOG_INFO, msg)
    except Exception:
        pass
    print(msg, file=sys.stderr, flush=True)


def load_policy():
    path = Path(POLICY_FILE)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return DEFAULT_POLICY


def parse_command(command: str):
    """拆成 argv；含控制字符、无法解析或为空则返回 None。"""
    if any(ord(c) < 32 and c != " " for c in command):
        return None
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        return None
    return argv or None


def matches_pattern(argv, pattern: str) -> bool:
    ptoks = shlex.split(pattern, posix=True)
    if not ptoks:
        return False
    if ptoks[-1] == "*":
        fixed = ptoks[:-1]
        if not fixed or argv[: len(fixed)] != fixed:
            return False
        extra = argv[len(fixed):]
        return all(a not in DENY_ARGS and SAFE_ARG.match(a) for a in extra)
    return argv == ptoks


def allowed(argv, policy: dict) -> bool:
    patterns = policy.get("allowed_patterns", [])
    return any(matches_pattern(argv, p) for p in patterns if isinstance(p, str))


def peer_uid(conn) -> int:
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", creds)[2]
    except Exception:
        return -1


def handle_client(conn):
    uid = peer_uid(conn)
    raw = conn.recv(MAX_COMMAND_BYTES + 1)
    if len(raw) > MAX_COMMAND_BYTES:
        audit(f"uid={uid} REJECT too-long")
        conn.sendall(b"ERROR: command too long\n")
        return
    data = raw.decode("utf-8", errors="replace").strip()
    if not data:
        conn.sendall(b"ERROR: empty command\n")
        return
    argv = parse_command(data)
    if argv is None:
        audit(f"uid={uid} REJECT unparsable {data!r}")
        conn.sendall(b"DENIED: unparsable command\n")
        return
    try:
        policy = load_policy()
    except Exception as e:
        audit(f"uid={uid} ERROR policy {e}")
        conn.sendall(b"ERROR: policy unavailable\n")
        return
    if not allowed(argv, policy):
        audit(f"uid={uid} DENY {argv!r}")
        conn.sendall(f"DENIED: {data}\n".encode("utf-8"))
        return
    audit(f"uid={uid} RUN {argv!r}")
    try:
        result = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": SAFE_PATH, "LANG": "C"},
        )
        out = result.stdout or ""
        err = result.stderr or ""
        payload = out + ("\n" + err if err else "")
        conn.sendall(payload.encode("utf-8"))
    except Exception as e:
        conn.sendall(f"ERROR: {e}\n".encode("utf-8"))


def main():
    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)
    old_umask = os.umask(0o117)  # 创建 socket 时即为 0660，避免 bind 后 chmod 前的竞态窗口
    try:
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(SOCKET_PATH)
    finally:
        os.umask(old_umask)
    os.chmod(SOCKET_PATH, 0o660)
    server.listen(5)
    while True:
        conn, _ = server.accept()
        try:
            conn.settimeout(5)
            handle_client(conn)
        except Exception as e:
            audit(f"ERROR handler {e}")
        finally:
            conn.close()


if __name__ == "__main__":
    main()
