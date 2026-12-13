"""Tests for the amdgpu Prometheus exporter (standard library, fake sysfs tree)."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("gpu_exporter", Path(__file__).with_name("gpu-exporter.py"))
gpu_exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu_exporter)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class GpuExporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        amd = self.root / "card1" / "device"
        write(amd / "vendor", "0x1002\n")
        write(amd / "gpu_busy_percent", "37\n")
        write(amd / "mem_info_gtt_used", "109933002752\n")
        write(amd / "mem_info_gtt_total", "128849018880\n")
        hwmon = amd / "hwmon" / "hwmon6"
        write(hwmon / "temp1_input", "27000\n")
        write(hwmon / "temp1_label", "edge\n")
        write(hwmon / "power1_input", "16021000\n")
        write(hwmon / "power1_average", "15982000\n")
        write(hwmon / "power1_label", "PPT\n")
        write(hwmon / "freq1_input", "600000000\n")
        write(self.root / "card0" / "device" / "vendor", "0x8086\n")
        write(self.root / "card0" / "device" / "gpu_busy_percent", "99\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_collects_amd_cards_only_with_scaled_units(self):
        samples = {(name, tuple(sorted(labels.items()))): value
                   for name, labels, value in gpu_exporter.collect(str(self.root))}
        card = ("card", "card1")
        self.assertEqual(samples[("amdgpu_gpu_busy_percent", (card,))], 37)
        self.assertEqual(samples[("amdgpu_memory_used_bytes", (card, ("pool", "gtt")))], 109933002752)
        self.assertEqual(samples[("amdgpu_temperature_celsius", (card, ("sensor", "edge")))], 27)
        self.assertAlmostEqual(samples[("amdgpu_power_watts", (card, ("sensor", "PPT")))], 15.982)
        self.assertEqual(samples[("amdgpu_clock_hertz", (card, ("sensor", "freq1")))], 6e8)
        self.assertFalse(any(labels == (("card", "card0"),) for _, labels in samples))
        self.assertFalse(any(name == "amdgpu_memory_used_bytes" and ("pool", "vram") in labels
                             for name, labels in samples))

    def test_render_prometheus_text(self):
        text = gpu_exporter.render(gpu_exporter.collect(str(self.root))).decode()
        self.assertIn("# TYPE amdgpu_memory_used_bytes gauge\n", text)
        self.assertIn('amdgpu_memory_used_bytes{card="card1",pool="gtt"} 1.09933e+11\n', text)
        self.assertEqual(gpu_exporter.render([]), b"\n")


if __name__ == "__main__":
    unittest.main()
