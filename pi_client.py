"""
pi_client.py
============
Runs on each Raspberry Pi.
Registers with the CTFd plugin and executes Python scripts
when a challenge is solved.

Install:
    pip install flask requests

Run:
    python pi_client.py
"""

import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

import requests
from flask import Flask, jsonify, request

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s — %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger(__name__)

# STARTUP
print("=" * 50)
print("  CTF City — Pi Client")
print("=" * 50)

while True:
    pi_id = input("Enter Pi ID (e.g. rasp1, rasp2): ").strip().lower()
    if pi_id: break
    print("Pi ID cannot be empty.")

host_ip   = input("Enter CTFd host IP (e.g. 192.168.1.10): ").strip()
host_port = input("Enter CTFd port [8000]: ").strip() or "8000"

HOST_URL      = f"http://{host_ip}:{host_port}"
PLUGIN_API    = f"{HOST_URL}/plugins/ctf_city/api"
PI_ID         = pi_id
LISTEN_PORT   = 5001
HEARTBEAT_INT = 10   # seconds between heartbeats

print(f"\n  Pi ID    : {PI_ID}")
print(f"  CTFd     : {HOST_URL}")
print(f"  Plugin   : {PLUGIN_API}")
print(f"  Listening: port {LISTEN_PORT}")
print("=" * 50)

# SCRIPT SANITISER
# Pre-injects GPIO + time, strips any other imports
def sanitise_script(script_code: str) -> str:
    clean_lines = []
    for line in script_code.splitlines():
        if re.match(r'^\s*(import |from .+ import)', line):
            logger.warning(f"Removed disallowed import: {line.strip()}")
            continue
        clean_lines.append(line)

    header = (
        "import RPi.GPIO as GPIO\n"
        "import time\n"
        "\n"
    )
    return header + "\n".join(clean_lines)


# SCRIPT EXECUTION
def run_script(script_code: str, challenge_id: int = 0):
    """Sanitise and execute a script in a background thread."""
    def _run():
        tmp_path = None
        try:
            safe_code = sanitise_script(script_code)

            with tempfile.NamedTemporaryFile(
                mode='w', suffix='.py',
                prefix=f'ctf_chal_{challenge_id}_',
                delete=False
            ) as f:
                f.write(safe_code)
                tmp_path = f.name

            logger.info(f"Running script for challenge #{challenge_id}")
            print(f"\n[>>] Executing script for challenge #{challenge_id}...")

            result = subprocess.run(
                [sys.executable, tmp_path],
                capture_output=True, text=True, timeout=30
            )

            if result.stdout: print(f"[OUT] {result.stdout.strip()}")
            if result.stderr: print(f"[ERR] {result.stderr.strip()}")

            if result.returncode == 0:
                logger.info(f"Script for challenge #{challenge_id} completed OK")
            else:
                logger.error(f"Script for challenge #{challenge_id} exited with code {result.returncode}")

        except subprocess.TimeoutExpired:
            logger.error(f"Script for challenge #{challenge_id} timed out after 30s")
        except Exception as e:
            logger.error(f"Script execution error: {e}")
        finally:
            if tmp_path:
                try: os.unlink(tmp_path)
                except: pass

    threading.Thread(target=_run, daemon=True).start()


# REGISTRATION + HEARTBEAT
def register():
    try:
        r = requests.get(
            f"{PLUGIN_API}/pi/register",
            params={"pi_id": PI_ID, "port": LISTEN_PORT},
            timeout=5
        )
        if r.status_code == 200:
            logger.info(f"Registered with CTFd plugin as '{PI_ID}'")
            return True
        logger.warning(f"Registration failed: {r.status_code}")
        return False
    except requests.RequestException as e:
        logger.warning(f"Could not register: {e}")
        return False


def heartbeat_loop(registered: bool):
    """Keep the Pi marked online. Re-registers if the first attempt failed
    or if CTFd was restarted and has forgotten us."""
    while True:
        time.sleep(HEARTBEAT_INT)

        if not registered:
            registered = register()
            continue

        try:
            r = requests.get(
                f"{PLUGIN_API}/pi/{PI_ID}/heartbeat",
                timeout=3
            )
            # CTFd only updates a Pi it already knows about, so a 404 here
            # means our registration is gone and we need to make it again.
            if r.status_code == 404:
                logger.warning("CTFd doesn't know this Pi, re-registering")
                registered = register()
        except requests.RequestException:
            registered = False   # try registering again next cycle


# FLASK RECEIVER
# CTFd plugin pushes scripts directly here
receiver = Flask(__name__)

@receiver.route("/execute", methods=["POST"])
def handle_execute():
    data         = request.get_json(silent=True) or {}
    script       = data.get("script", "")
    challenge_id = data.get("challenge_id", 0)

    if not script:
        return jsonify({"success": False, "error": "No script provided"}), 400

    logger.info(f"Script received for challenge #{challenge_id}")
    run_script(script, challenge_id)
    return jsonify({"success": True, "pi_id": PI_ID})


@receiver.route("/status", methods=["GET"])
def status():
    return jsonify({
        "success": True,
        "pi_id":   PI_ID,
        "host":    HOST_URL,
    })


def run_receiver():
    receiver.run(host="0.0.0.0", port=LISTEN_PORT, debug=False, use_reloader=False)


# MAIN
if __name__ == "__main__":
    # Register with plugin
    registered = register()
    if not registered:
        print("\n[!] Could not reach CTFd. Will keep retrying in background.\n")

    # Background heartbeat (also retries registration if needed)
    threading.Thread(target=heartbeat_loop, args=(registered,), daemon=True).start()

    # Start Flask receiver — blocks main thread
    print(f"[*] Listening for scripts on port {LISTEN_PORT}...")
    try:
        run_receiver()
    except KeyboardInterrupt:
        print("\n[*] Shutting down.")
