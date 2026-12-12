#!/usr/bin/env python3
from pathlib import Path
import runpy
import sys

GIB = 1024**3
root = Path(__file__).resolve().parent
download = runpy.run_path(str(root / "download-model.py"))


def fail(message):
    print(f"GLM startup refused: {message}", file=sys.stderr)
    sys.exit(78)


gtt_paths = list(Path("/sys/class/drm").glob("card*/device/mem_info_gtt_total"))
if not gtt_paths or max(int(p.read_text()) for p in gtt_paths) < 110 * GIB:
    fail("GPU GTT is below 110 GiB. Reboot with the prepared GTT settings first.")

memory = {}
for line in Path("/proc/meminfo").read_text().splitlines():
    name, value = line.split(":", 1)
    memory[name] = int(value.split()[0]) * 1024
if memory["MemAvailable"] < 108 * GIB:
    fail("Less than 108 GiB RAM available. Stop other memory-heavy workloads first.")

if not (root / "models" / "verified").is_file():
    fail("Model download/checksum verification is incomplete. Run download-model.py.")
for number, size, _ in download["SHARDS"]:
    path = download["DIRECTORY"] / f"GLM-5.3-Flash-UD-IQ2_XXS-{number:05d}-of-00004.gguf"
    if not path.is_file() or path.stat().st_size != size:
        fail(f"Missing or incomplete model shard: {path.name}")
print("GTT, available RAM, and model prerequisites passed.")
