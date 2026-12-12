#!/usr/bin/env python3
import concurrent.futures
import hashlib
from pathlib import Path
import subprocess

REVISION = "a38483c8cd5df544f53d70fb281afe97369d5ab6"
DIRECTORY = Path(__file__).resolve().parent / "models" / "UD-IQ2_XXS"
SHARDS = [
    (1, 9429984, "337870cefce5fb34b2aa3ade54a0fbf61676697f7f9a906670c20edde74561f4"),
    (2, 49896298080, "d51a3d9ca05022d53e71753df75ee64ed5fd4e47655650ae023e9717b3ec158d"),
    (3, 49248507840, "89180f13784dc1128586b98adf1ca876279881a20bc4f01747703ce352563372"),
    (4, 2690716000, "9e0ef47daa1fdffce3cf2ac1594ce4634d176ad018be6e692729757f38d5fbf6"),
]


def download(shard):
    number, size, expected = shard
    name = f"GLM-5.3-Flash-UD-IQ2_XXS-{number:05d}-of-00004.gguf"
    target = DIRECTORY / name
    partial = target.with_suffix(".gguf.partial")
    if not target.exists():
        if not partial.exists() or partial.stat().st_size != size:
            url = (
                "https://huggingface.co/unsloth/GLM-5.3-Flash-GGUF/resolve/"
                f"{REVISION}/UD-IQ2_XXS/{name}"
            )
            print(f"Downloading {name} ({size} bytes)", flush=True)
            subprocess.run(
                ["curl", "--fail", "--location", "--silent", "--show-error",
                 "--retry", "8", "--retry-delay", "5", "--connect-timeout", "30",
                 "--speed-limit", "1024", "--speed-time", "180",
                 "--continue-at", "-", "--output", str(partial), url],
                check=True,
            )
        candidate = partial
    else:
        candidate = target
    if candidate.stat().st_size != size:
        raise RuntimeError(f"Incorrect size for {candidate}")
    print(f"Verifying SHA256: {name}", flush=True)
    with candidate.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise RuntimeError(f"SHA256 mismatch for {candidate}: {actual}")
    if candidate == partial:
        partial.rename(target)
    print(f"Verified: {name}", flush=True)


if __name__ == "__main__":
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    verified = DIRECTORY.parent / "verified"
    verified.unlink(missing_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(download, SHARDS))
    verified.write_text(f"{REVISION}\n")
    print("All four pinned model shards verified.", flush=True)
