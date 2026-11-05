"""Verify source archive files against immutable upstream Git blob hashes."""
import hashlib
import json
from pathlib import Path
import urllib.request

HERE = Path(__file__).resolve().parent
COMMITS = {"AIOS": "292d98f78c835499df18cdb6de6325bba1895862",
           "Cerebrum": "ab7e434aa9cf3109ffd819779c06c08569218c71"}
result = {}
for name, commit in COMMITS.items():
    url = f"https://api.github.com/repos/agiresearch/{name}/git/trees/{commit}?recursive=1"
    request = urllib.request.Request(url, headers={"User-Agent": "ThreshCore-G0-freeze"})
    with urllib.request.urlopen(request, timeout=30) as response:
        tree = json.load(response)
    if tree.get("truncated"):
        raise RuntimeError("upstream tree truncated")
    root = Path("/home/dministrator/aios-minimal/src") / name
    mismatches, missing, matched = [], [], 0
    for item in tree["tree"]:
        if item["type"] != "blob":
            continue
        path = root / item["path"]
        if not path.is_file():
            missing.append(item["path"])
            continue
        data = path.read_bytes()
        digest = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if digest != item["sha"]:
            mismatches.append(item["path"])
        else:
            matched += 1
    result[name] = {"upstream": f"https://github.com/agiresearch/{name}", "commit": commit,
                    "matched_files": matched, "modified_files": mismatches, "missing_files": missing,
                    "all_upstream_files_match": not mismatches and not missing}
result["integration_kernel_sha256"] = hashlib.sha256((HERE/"kernel.py").read_bytes()).hexdigest()
(HERE/"runs/upstream-lock.json").write_text(json.dumps(result, indent=2))
print(json.dumps(result))
