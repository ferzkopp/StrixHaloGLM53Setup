"""Prometheus exporter for the AMD iGPU (amdgpu sysfs), on loopback for Prometheus.

node_exporter does not report GTT, the unified memory that holds the GLM model on Strix
Halo, so this reads it with the GPU load, temperature, power and clock of every AMD card:
  amdgpu_gpu_busy_percent, amdgpu_memory_{used,total}_bytes{pool="gtt|vram"},
  amdgpu_temperature_celsius, amdgpu_power_watts, amdgpu_clock_hertz (labels: card, sensor)
"""
import glob
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = ("127.0.0.1", 9101)
DRM = os.environ.get("DRM_ROOT", "/sys/class/drm")
HELP = {
    "amdgpu_gpu_busy_percent": ("gauge", "GPU busy percentage."),
    "amdgpu_memory_used_bytes": ("gauge", "Used GPU memory by pool (gtt: unified system memory)."),
    "amdgpu_memory_total_bytes": ("gauge", "GPU memory size by pool."),
    "amdgpu_temperature_celsius": ("gauge", "hwmon temperature sensors."),
    "amdgpu_power_watts": ("gauge", "hwmon power sensors (average when available)."),
    "amdgpu_clock_hertz": ("gauge", "hwmon clock sensors."),
}


def read_number(path):
    try:
        with open(path) as handle:
            return float(handle.read().strip())
    except (OSError, ValueError):
        return None


def read_label(path, default):
    try:
        with open(path) as handle:
            return handle.read().strip() or default
    except OSError:
        return default


def collect(root=DRM):
    """Return (metric, labels, value) samples for every AMD card under root."""
    samples = []
    for device in sorted(glob.glob(os.path.join(root, "card[0-9]*", "device"))):
        card = os.path.basename(os.path.dirname(device))
        try:
            with open(os.path.join(device, "vendor")) as handle:
                if handle.read().strip() != "0x1002":
                    continue
        except OSError:
            continue
        busy = read_number(os.path.join(device, "gpu_busy_percent"))
        if busy is not None:
            samples.append(("amdgpu_gpu_busy_percent", {"card": card}, busy))
        for pool in ("gtt", "vram"):
            for kind in ("used", "total"):
                value = read_number(os.path.join(device, f"mem_info_{pool}_{kind}"))
                if value is not None:
                    samples.append((f"amdgpu_memory_{kind}_bytes", {"card": card, "pool": pool}, value))
        for hwmon in sorted(glob.glob(os.path.join(device, "hwmon", "hwmon*"))):
            for prefix, metric, scale in (("temp", "amdgpu_temperature_celsius", 1e-3),
                                          ("power", "amdgpu_power_watts", 1e-6),
                                          ("freq", "amdgpu_clock_hertz", 1.0)):
                for path in sorted(glob.glob(os.path.join(hwmon, f"{prefix}[0-9]*_input"))):
                    base = path[:-len("_input")]
                    value = read_number(base + "_average") if prefix == "power" else None
                    value = read_number(path) if value is None else value
                    if value is not None:
                        sensor = read_label(base + "_label", os.path.basename(base))
                        samples.append((metric, {"card": card, "sensor": sensor}, value * scale))
    return samples


def render(samples):
    lines = []
    for metric, (kind, text) in HELP.items():
        rows = [(labels, value) for name, labels, value in samples if name == metric]
        if not rows:
            continue
        lines += [f"# HELP {metric} {text}", f"# TYPE {metric} {kind}"]
        for labels, value in rows:
            label_text = ",".join(f'{key}="{val}"' for key, val in sorted(labels.items()))
            lines.append(f"{metric}{{{label_text}}} {value:g}")
    return ("\n".join(lines) + "\n").encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/metrics":
            self.send_error(404)
            return
        body = render(collect())
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if not collect():
        print(f"gpu-exporter: no AMD GPU under {DRM}", file=sys.stderr, flush=True)
    server = ThreadingHTTPServer(LISTEN, Handler)
    print(f"gpu-exporter: listening on {LISTEN[0]}:{LISTEN[1]}", flush=True)
    server.serve_forever()
