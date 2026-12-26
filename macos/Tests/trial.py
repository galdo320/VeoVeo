"""Exercise the packaged UI, RTSP ingestion, four recordings and optional local caption."""
import argparse
import json
import os
from pathlib import Path
import subprocess as sp

parser = argparse.ArgumentParser()
parser.add_argument("bundle", type=Path)
parser.add_argument("--cpu", choices=("x86_64", "arm64"), required=True)
parser.add_argument("--model", choices=("E2B", "E4B"))
parser.add_argument("--library", type=Path, help="Optional directory containing only the predownloaded weights")
options = parser.parse_args()
app = options.bundle.resolve()
if app.name != "VeoVeo.app" or not app.is_dir():
    parser.error("Select VeoVeo.app")
if options.library and not options.model:
    parser.error("--library requires --model")
sp.run(["/usr/bin/codesign","--verify","--strict","--deep","--all-architectures",app], check=True)
cmd = ["/usr/bin/arch","-"+options.cpu,app/"Contents/MacOS/VeoVeo","--run-trial",
       "-ApplePersistenceIgnoreState","YES","-NSQuitAlwaysKeepsWindows","NO"]
env = {"HOME":str(Path.home()), "PATH":"/usr/bin:/bin", "LANG":"en_US.UTF-8"}
if options.model:
    cmd.append("--"+options.model)
    if options.library:
        env["VEO_TEST_MODELS"] = str(options.library.resolve())
test = sp.run(cmd, env=env, text=True, capture_output=True, timeout=300)
lines = [line for line in test.stdout.splitlines() if line.startswith("{")]
if len(lines) != 1:
    raise SystemExit("No valid result. Test on a Mac signed in to a graphical session.")
data = json.loads(lines[0])
print(json.dumps(data, ensure_ascii=False))
intel = data["architecture"] == "Intel" or "Rosetta" in data["architecture"]
if intel != (options.cpu == "x86_64"):
    raise SystemExit("Architecture mismatch")
for key, minimum in (("first",1),("fps",16),("audio",101),("playback",12)):
    if len(data[key]) != 4 or min(data[key]) < minimum:
        raise SystemExit("Check failed: "+key)
if options.model:
    sample = data.get("caption") or {}
    expected = "gemma" if options.model == "E2B" else "gemma4b"
    if data.get("model") != expected or sample.get("state") != "passed" or sample.get("ms",0) <= 0:
        raise SystemExit("Caption check failed")
if data["files"] != 4 or data["error"] or test.returncode != 0:
    raise SystemExit("Recording check failed")
print("OK · local Mac trial")
