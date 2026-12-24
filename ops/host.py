"""Run beside docker-compose.yml. The only allowed target is an operator-pinned 2.1.0 image."""

import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path


def docker(*args, image=None, timeout=120):
    env = os.environ.copy()
    if image:
        env["RELAY_IMAGE"] = image
    return subprocess.check_output(
        ["docker", *args], text=True, env=env, timeout=timeout
    ).strip()


def switch(current, target):
    override = Path("docker-compose.override.yml")
    if override.exists():
        raise SystemExit(
            "Existing compose override found. Use a dedicated project directory."
        )
    docker("compose", "stop", "relay")
    created = False
    try:
        docker(
            "compose",
            "run",
            "--no-deps",
            "--rm",
            "-T",
            "relay",
            "python",
            "store.py",
            "prepare-2.1",
            image=current,
        )
        with override.open("x") as f:
            created = True
            json.dump({"services": {"relay": {"image": target}}}, f)
        config = json.loads(docker("compose", "config", "--format", "json"))
        if config["services"]["relay"]["image"] != target:
            raise RuntimeError("Compose override not applied")
        docker(
            "compose",
            "up",
            "-d",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "90",
            "relay",
        )
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError):
        if created:
            override.unlink()
        docker(
            "compose", "up", "-d", "--pull", "never", "--wait", "relay", image=current
        )
        raise


def monitor(previous):
    if not re.fullmatch(r"[a-z0-9./_:-]+:v?2\.1\.0", previous) or previous.startswith(
        "-"
    ):
        raise SystemExit("Specify a locally installed 2.1.0 image tag")
    target = docker("image", "inspect", "--format", "{{.Id}}", previous)
    if not re.fullmatch("sha256:[a-f0-9]{64}", target):
        raise SystemExit("Invalid local image")
    if (
        not Path("docker-compose.yml").is_file()
        or Path("docker-compose.override.yml").exists()
    ):
        raise SystemExit(
            "Run in the original project without additional override files"
        )
    failed = False
    while True:
        try:
            container = docker("compose", "ps", "-q", "relay")
            if not container:
                raise RuntimeError("Container stopped")
            current = docker("inspect", "--format", "{{.Image}}", container)
            if current == target:
                return
            if (
                docker("inspect", "--format", "{{.State.Health.Status}}", container)
                != "healthy"
            ):
                raise RuntimeError("Container unhealthy")
            command = docker(
                "compose",
                "exec",
                "-T",
                "relay",
                "python",
                "store.py",
                "host",
                previous,
                "yes" if failed else "no",
                timeout=20,
            )
        except (subprocess.SubprocessError, RuntimeError):
            failed = True
        else:
            failed = False
            if command == "rollback":
                switch(current, target)
                return
        time.sleep(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous", required=True)
    monitor(parser.parse_args().previous)
