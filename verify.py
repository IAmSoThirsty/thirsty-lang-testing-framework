"""Verify the framework, including positive and negative controls."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

parser = argparse.ArgumentParser()
parser.add_argument("--runtime", required=True)
parser.add_argument("--entrypoint")
args = parser.parse_args()
root = Path(__file__).resolve().parent
env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
if args.entrypoint:
    command = [args.entrypoint]
else:
    command = [sys.executable, "-m", "tl_test_runner"]
    env["PYTHONPATH"] = str(root / "src")


def run(folder, *extra):
    return subprocess.run([*command, str(folder), "--runtime", args.runtime, "--format", "json", *extra],
                          cwd=root, env=env, capture_output=True, encoding="utf-8", timeout=40)


suite = root / "examples/suite"
serial = run(suite)
parallel = run(suite, "--jobs", "4")
assert serial.returncode == parallel.returncode == 0 and serial.stdout == parallel.stdout, (serial, parallel)
report = json.loads(serial.stdout)
assert report["summary"] == {"pass": 4, "fail": 0, "timeout": 0}
print("PASS deterministic discovery and serial/parallel JSON")
cases = {c["id"]: c for c in report["cases"]}
assert cases["native-assertions"]["status"] == "pass"
print("PASS native guest assertions")
assert cases["stub-response"]["status"] == "pass"
print("PASS local stub response")
assert cases["denied-write"]["status"] == "pass" and cases["denied-write"]["exit"] == 2
print("PASS denied write leaves fixture unchanged")
assert cases["entry-coverage"]["coverage"] == {"selected": [2, 4, 6, 8], "reached": [2, 4, 8], "not_reached": [6]}
print("PASS real selected-line coverage reports taken and untaken lines")

failed = run(root / "examples/intentional-failure")
assert failed.returncode == 1 and json.loads(failed.stdout)["cases"][0]["mismatches"] == ["exit"], failed
print("PASS unexpected assertion failure exits 1")
limited = run(root / "examples/intentional-timeout")
assert limited.returncode == 124 and json.loads(limited.stdout)["summary"]["timeout"] == 1, limited
print("PASS timeout exits 124")
bad_jobs = run(suite, "--jobs", "0")
assert bad_jobs.returncode == 2 and "--jobs" in bad_jobs.stderr, bad_jobs
print("PASS invalid runner configuration exits 2")
with TemporaryDirectory() as temp:
    path = Path(temp)
    bad = {"id": "invalid", "program": "../guard.thirsty", "expected_exit": 0, "stdout": ""}
    (path / "invalid.case.json").write_text(json.dumps(bad))
    invalid = run(path)
    assert invalid.returncode == 2 and "traversal" in invalid.stderr, invalid
print("PASS out-of-fixture program path is rejected")
print("9/9 integration checks passed")
