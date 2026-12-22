"""Run trusted Thirsty-Lang fixtures with explicit, per-case authority."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

SCHEMA = 1
CASE_KEYS = {"id", "program", "policy", "expected_exit", "stdout", "stderr_contains",
             "fixture_files", "expected_files", "timeout_seconds", "coverage_lines"}
TRACE = re.compile(r'Paused at (".*"):(\d+):(\d+)')
MAX_SOURCE = 65536


def rel(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value):
        raise ValueError("expected a simple relative fixture path")
    p = Path(value)
    if any(part in {".", ".."} for part in value.split("/")):
        raise ValueError("fixture traversal is not allowed")
    return p


def read(path, limit=MAX_SOURCE):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds its byte limit")
    return data


def load_suite(root):
    result = []
    seen = set()
    for path in sorted(root.rglob("*.case.json")):
        if not path.resolve().is_relative_to(root):
            raise ValueError("case manifest is outside the suite")
        case = json.loads(read(path))
        if not isinstance(case, dict) or case.keys() - CASE_KEYS:
            raise ValueError(f"{path.name}: invalid case fields")
        key = case.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", key) or key in seen:
            raise ValueError(f"{path.name}: missing, invalid or duplicate case ID")
        seen.add(key)
        required = {"program", "expected_exit", "stdout"}
        if not required <= case.keys():
            raise ValueError(f"{key}: missing required fields")
        if type(case["expected_exit"]) is not int or not 0 <= case["expected_exit"] <= 125:
            raise ValueError(f"{key}: invalid expected exit")
        if not isinstance(case["stdout"], str) or not isinstance(case.get("stderr_contains", ""), str):
            raise ValueError(f"{key}: expected output must be text")
        timeout = case.get("timeout_seconds", 5)
        if type(timeout) not in {int, float} or not 0.05 <= timeout <= 30:
            raise ValueError(f"{key}: timeout must be from 0.05 to 30 seconds")
        lines = case.get("coverage_lines", [])
        if not isinstance(lines, list) or any(type(n) is not int or n < 1 for n in lines) or len(set(lines)) != len(lines):
            raise ValueError(f"{key}: invalid coverage line list")
        fixture = case.get("fixture_files", {})
        expected = case.get("expected_files", {})
        if (not isinstance(fixture, dict) or not isinstance(expected, dict)
                or any(not isinstance(x, str) for x in fixture.values())
                or any(x is not None and not isinstance(x, str) for x in expected.values())):
            raise ValueError(f"{key}: invalid fixture file contents")
        for f in set(fixture) | set(expected):
            rel(f)
        for item in ("program", "policy"):
            if item not in case:
                continue
            source = (path.parent / rel(case[item])).resolve()
            if not source.is_relative_to(root) or not source.is_file():
                raise ValueError(f"{key}: missing or out-of-suite {item}")
            data = read(source)
            if item == "program" and any(n > len(data.splitlines()) for n in lines):
                raise ValueError(f"{key}: coverage line outside the entry program")
            case[item] = data
        result.append(case)
    if not result:
        raise ValueError("no *.case.json manifests found")
    return sorted(result, key=lambda x: x["id"])


def run_case(cli, case):
    report = {"id": case["id"], "exit": None, "status": "fail", "mismatches": []}
    with TemporaryDirectory(prefix="tl-test-") as directory:
        work = Path(directory)
        (work / "program.thirsty").write_bytes(case["program"])
        template = case.get("policy", b"when true => DENY\n").decode()
        policy = re.sub(r"\{\{fixture:([^{}]+)\}\}",
                        lambda m: json.dumps(str(work / rel(m.group(1)))), template)
        (work / "policy.tarl").write_text(policy, encoding="utf-8")
        for name, data in case.get("fixture_files", {}).items():
            path = work / rel(name)
            if path.parts[len(work.parts)] in {"program.thirsty", "policy.tarl", "debug.txt"}:
                raise ValueError("fixture name conflicts with runner files")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data.encode())
        cmd = [cli, "run", "--policy", "policy.tarl", "--path-guard-root", str(work),
               "--max-stdout-bytes", "16384", "--max-file-output-bytes", "65536"]
        lines = case.get("coverage_lines", [])
        if lines:
            (work / "debug.txt").write_text("step\n" * 9000, encoding="ascii")
            cmd.extend(["--debug-commands", "debug.txt"])
        cmd.append("program.thirsty")
        try:
            proc = subprocess.run(cmd, cwd=work, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=case.get("timeout_seconds", 5))
        except subprocess.TimeoutExpired:
            report["status"] = "timeout"
            return report
        report["exit"] = proc.returncode
        err = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != case["expected_exit"]:
            report["mismatches"].append("exit")
        if proc.stdout.replace(b"\r\n", b"\n") != case["stdout"].encode():
            report["mismatches"].append("stdout")
        if case.get("stderr_contains", "") not in err:
            report["mismatches"].append("stderr")
        if lines:
            hits = set()
            for row in err.splitlines():
                match = TRACE.fullmatch(row)
                if match and Path(json.loads(match.group(1))).name == "program.thirsty":
                    hits.add(int(match.group(2)))
            reached = sorted(hits.intersection(lines))
            report["coverage"] = {"selected": sorted(lines), "reached": reached,
                                  "not_reached": sorted(set(lines) - hits)}
            if "Debugger command stream ended" in err:
                report["mismatches"].append("incomplete coverage trace")
        for name, value in sorted(case.get("expected_files", {}).items()):
            path = work / rel(name)
            if not path.resolve().is_relative_to(work):
                report["mismatches"].append(f"out-of-fixture output: {name}")
            elif value is None:
                if path.exists() or path.is_symlink():
                    report["mismatches"].append(f"unexpected file: {name}")
            elif not path.is_file() or read(path) != value.encode():
                report["mismatches"].append(f"file contents: {name}")
        if not report["mismatches"]:
            report["status"] = "pass"
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tl-test")
    parser.add_argument("suite", type=Path, help="directory with *.case.json fixtures")
    parser.add_argument("--runtime", default="thirsty")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--format", choices=["text", "json"], default="text")
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.jobs <= 8:
            raise ValueError("--jobs must be between 1 and 8")
        cli = shutil.which(args.runtime)
        if cli is None:
            raise ValueError("Thirsty-Lang CLI not found")
        cli = str(Path(cli).absolute())
        version = subprocess.run([cli, "--version"], capture_output=True, timeout=5, check=True)
        if version.stdout.strip() != b"Thirsty-Lang 0.9.25":
            raise ValueError("runtime must be Thirsty-Lang 0.9.25")
        cases = load_suite(args.suite.resolve())
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = list(pool.map(lambda case: run_case(cli, case), cases))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"tl-test: {exc}", file=sys.stderr)
        return 2
    summary = {label: sum(c["status"] == label for c in results) for label in ("pass", "fail", "timeout")}
    if args.format == "json":
        print(json.dumps({"schema": SCHEMA, "runtime": "0.9.25", "cases": results, "summary": summary}, sort_keys=True))
    else:
        for result in results:
            print(f'{result["status"].upper()} {result["id"]}')
            for issue in result["mismatches"]:
                print(f"  {issue}")
            if "coverage" in result:
                data = result["coverage"]
                print(f'  Reached lines: {data["reached"]}; not reached: {data["not_reached"]}')
        print(" ".join(f"{label}={n}" for label, n in summary.items()))
    return 124 if summary["timeout"] else int(bool(summary["fail"]))


if __name__ == "__main__":
    raise SystemExit(main())
