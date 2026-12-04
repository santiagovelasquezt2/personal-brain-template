#!/usr/bin/python3
"""Run every test file with this Python and report one result. `make test` calls this."""
import subprocess, sys, time
from pathlib import Path

files = [Path(__file__).with_name("qa.py")] + sorted(Path(__file__).parent.glob("test_*.py"))
failed = []
for f in files:
    start = time.time()
    r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True)
    lines = r.stdout.splitlines()
    passes, skips = sum(l.startswith("PASS ") for l in lines), [l for l in lines if l.startswith("SKIP ")]
    bad = [l for l in lines if l.startswith("FAIL ")]
    print("%-22s %3d passed, %d failed, %d skipped  (%.0fs)" % (f.name, passes, len(bad), len(skips), time.time() - start))
    for l in bad + skips:
        print("    " + l)
    if r.returncode != 0:
        failed.append(f.name)
        if not bad:
            print("    exit %d\n%s" % (r.returncode, "\n".join(("    " + l) for l in (r.stdout + r.stderr).splitlines()[-15:])))
print("\nPython %s: %s" % (sys.version.split()[0], "all test files passed" if not failed else "FAILED: " + ", ".join(failed)))
sys.exit(1 if failed else 0)
