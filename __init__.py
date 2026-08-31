"""
CTF City Pi Plugin
==================
CTFd plugin that hooks into solve events and sends Python scripts
to Raspberry Pis when a challenge is solved.

Install:
    Copy this folder to CTFd/CTFd/plugins/ctf_city/

Folder structure:
    CTFd/CTFd/plugins/ctf_city/
        __init__.py         this file
        assets/
            admin.html      admin page

Access admin page at: /plugins/ctf_city/
"""

import json
import logging
import os
import time
import threading
import secrets

import requests
from flask import Blueprint, jsonify, render_template, render_template_string, request, session
from CTFd.models import Challenges, Solves, db
from CTFd.utils.decorators import admins_only
from CTFd.plugins import register_plugin_assets_directory

logger = logging.getLogger(__name__)

#  STORAGE 
PLUGIN_DIR    = os.path.dirname(__file__)
DATA_DIR      = "/var/uploads/ctf_city"  # Don't create yet

MAPPINGS_FILE = os.path.join(DATA_DIR, "ctf_city_mappings.json")
PIS_FILE      = os.path.join(DATA_DIR, "ctf_city_pis.json")
CONFIG_FILE   = os.path.join(DATA_DIR, "ctf_city_config.json")



# DATA HELPERS
def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return default

def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

def load_mappings(): return load_json(MAPPINGS_FILE, {"mappings": {}, })
def save_mappings(d): save_json(MAPPINGS_FILE, d)
def load_pis():      return load_json(PIS_FILE, {"pis": {}})
def save_pis(p):     save_json(PIS_FILE, p)
def load_config():   return load_json(CONFIG_FILE, {"pi_port": 5001})
def save_config(c):  save_json(CONFIG_FILE, c)

# PI HEALTH CHECK (background thread — runs every 30s)
def _pi_health_check():
    """Pings each registered Pi and removes unreachable ones."""
    while True:
        time.sleep(30)
        try:
            pis = load_pis()
            config = load_config()
            pi_port = config.get("pi_port", 5001)
            removed = []

            for pi_id, pi_info in list(pis["pis"].items()):
                try:
                    r = requests.get(
                        f"http://{pi_info['pi_ip']}:{pi_port}/status",
                        timeout=3,
                    )
                    r.raise_for_status()
                    pis["pis"][pi_id]["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    pis["pis"][pi_id]["status"] = "online"
                except requests.RequestException:
                    removed.append(pi_id)

            for pi_id in removed:
                del pis["pis"][pi_id]
                logger.warning(f"[ctf_city] Pi '{pi_id}' unreachable — removed")

            save_pis(pis)
        except Exception as e:
            logger.error(f"[ctf_city] Health-check error: {e}")


# PI SIGNAL
def signal_pi(pi_ip: str, pi_port: int, script: str, challenge_id: int):
    """Send a script to a Pi to execute. Non-blocking."""
    def _send():
        url = f"http://{pi_ip}:{pi_port}/execute"
        try:
            r = requests.post(url, json={
                "script":       script,
                "challenge_id": challenge_id,
            }, timeout=5)
            r.raise_for_status()
            logger.info(f"[ctf_city] Script sent to {pi_ip} for challenge #{challenge_id}")
        except requests.RequestException as e:
            logger.error(f"[ctf_city] Failed to signal {pi_ip}: {e}")

    threading.Thread(target=_send, daemon=True).start()


def fire_scripts_for_challenge(challenge_id: int):
    """Look up mappings for this challenge and signal the correct Pis."""
    mappings  = load_mappings()
    pis       = load_pis()
    config    = load_config()
    pi_port   = config.get("pi_port", 5001)

    mapping = mappings["mappings"].get(str(challenge_id))
    if not mapping:
        return  # no mapping for this challenge

    script  = mapping.get("script", "")
    pi_id   = mapping.get("pi_id", "")
    enabled = mapping.get("enabled", True)

    if not enabled or not script or not pi_id:
        return

    pi_info = pis["pis"].get(pi_id)
    if not pi_info:
        logger.warning(f"[ctf_city] Pi '{pi_id}' not registered — cannot signal")
        return

    signal_pi(pi_info["pi_ip"], pi_port, script, challenge_id)



# PLUGIN REGISTRATION

def load(app):
    os.makedirs(DATA_DIR, exist_ok=True)
    with app.app_context():
        pass  
    # Start background health-check thread
    health_thread = threading.Thread(target=_pi_health_check, daemon=True)
    health_thread.start()
    logger.info("[ctf_city] Pi health-check thread started (every 30s)")

    # Register plugin assets directory
    register_plugin_assets_directory(
        app, base_path="/plugins/ctf_city/assets/"
    )

    blueprint = Blueprint(
        "ctf_city",
        __name__,
        template_folder="templates",
        url_prefix="/plugins/ctf_city"
    )

    #  ADMIN PAGE
    @blueprint.route("/", methods=["GET"])
    @blueprint.route("", methods=["GET"])
    @admins_only
    def admin_page():
        template_path = os.path.join(PLUGIN_DIR, "templates", "admin.html")
        with open(template_path, "r") as f:
            html = f.read()
    
    # Inject CSRF token into the HTML
        csrf_token = session.get('nonce', '')
        html = html.replace('</head>', f'''
            <script>
            window.init = window.init || {{}};
            window.init.csrfNonce = "{csrf_token}";
            </script>
            </head>
        ''')
    
        return html

# CONFIG ENDPOINT (GET to read, POST to save)
    @blueprint.route("/api/config", methods=["GET"])
    @admins_only
    def config_route():
    # If pi_port query param exists, save it
        pi_port = request.args.get("pi_port")
        if pi_port:
            config = load_config()
            config["pi_port"] = int(pi_port)
            save_config(config)
            return jsonify({"success": True, "config": config})
    # Otherwise just return current config
        return jsonify({"success": True, "config": load_config()})

    # GET ALL MAPPINGS 
    @blueprint.route("/api/mappings", methods=["GET"])
    @admins_only
    def get_mappings():
        mappings = load_mappings()
        # Enrich with challenge names
        result = []
        for chal_id, mapping in mappings["mappings"].items():
            chal = Challenges.query.get(int(chal_id))
            result.append({
                "challenge_id":   int(chal_id),
                "challenge_name": chal.name if chal else f"#{chal_id}",
                "challenge_category": chal.category if chal else "",
                "pi_id":          mapping.get("pi_id", ""),
                "script":         mapping.get("script", ""),
                "enabled":        mapping.get("enabled", True),
                "replayable":     mapping.get("replayable", True),
            })
        return jsonify({"success": True, "mappings": result})

    # SAVE MAPPING 
# SAVE MAPPING 
    @blueprint.route("/api/mappings/<int:challenge_id>/save", methods=["GET"])
    @admins_only
    def save_mapping(challenge_id):
        pi_id = request.args.get("pi_id", "").strip().lower()
        script = request.args.get("script", "").strip()
        enabled = request.args.get("enabled", "true").lower() == "true"
        replayable = request.args.get("replayable", "true").lower() == "true"
        
        mappings = load_mappings()
        mappings["mappings"][str(challenge_id)] = {
            "pi_id": pi_id,
            "script": script,
            "enabled": enabled,
            "replayable": replayable,
        }
        save_mappings(mappings)
        logger.info(f"[ctf_city] Mapping saved for challenge #{challenge_id}")
        return jsonify({"success": True})

    # DELETE MAPPING 
    @blueprint.route("/api/mappings/<int:challenge_id>/delete", methods=["GET"])
    @admins_only
    def delete_mapping(challenge_id):
        mappings = load_mappings()
        mappings["mappings"].pop(str(challenge_id), None)
        save_mappings(mappings)
        return jsonify({"success": True})

    # GET CTFd CHALLENGES 
    @blueprint.route("/api/challenges", methods=["GET"])
    @admins_only
    def get_challenges():
        chals = Challenges.query.order_by(Challenges.id.asc()).all()
        return jsonify({
            "success": True,
            "challenges": [
                {"id": c.id, "name": c.name, "category": c.category, "value": c.value}
                for c in chals
            ]
        })

    #  GET REGISTERED PIs 
    @blueprint.route("/api/pis", methods=["GET"])
    @admins_only
    def get_pis():
        return jsonify({"success": True, "pis": load_pis()["pis"]})

    #  PI REGISTRATION (called by pi_client.py) 
    @blueprint.route("/api/pi/register", methods=["GET"])
    def register_pi():
        pi_id = request.args.get("pi_id", "").strip().lower()
        pi_port = int(request.args.get("port", 5001))
        if not pi_id:
            return jsonify({"success": False, "error": "pi_id required"}), 400
        pi_ip = request.remote_addr
        pis   = load_pis()
        pis["pis"][pi_id] = {
            "pi_id":     pi_id,
            "pi_ip":     pi_ip,
            "pi_port":   pi_port,
            "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status":    "online",
        }
        save_pis(pis)
        logger.info(f"[ctf_city] Pi registered: {pi_id} @ {pi_ip}:{pi_port}")
        return jsonify({"success": True, "pi_id": pi_id})

    # PI HEARTBEAT 
    @blueprint.route("/api/pi/<pi_id>/heartbeat", methods=["GET"])
    def pi_heartbeat(pi_id):
        pis = load_pis()
        if pi_id in pis["pis"]:
            pis["pis"][pi_id]["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
            pis["pis"][pi_id]["status"]    = "online"
            save_pis(pis)
        return jsonify({"success": True})

    # PING PI 
    @blueprint.route("/api/ping/<pi_id>", methods=["GET"])
    @admins_only
    def ping_pi(pi_id):
        pis     = load_pis()
        pi_info = pis["pis"].get(pi_id.lower())
        if not pi_info:
            return jsonify({"success": False, "error": f"Pi '{pi_id}' not registered"}), 404
        config  = load_config()
        pi_port = config.get("pi_port", 5001)
        try:
            r = requests.get(
                f"http://{pi_info['pi_ip']}:{pi_port}/status", timeout=3
            )
            r.raise_for_status()
            return jsonify({"success": True, "pi_id": pi_id, "data": r.json()})
        except requests.RequestException as e:
            return jsonify({"success": False, "pi_id": pi_id, "error": str(e)})

    #  MANUAL TEST TRIGGER 
    # Change from POST to GET
    @blueprint.route("/api/test/<int:challenge_id>", methods=["GET"])
    @admins_only
    def test_trigger(challenge_id):
        fire_scripts_for_challenge(challenge_id)
        return jsonify({"success": True, "message": f"Test trigger fired for challenge #{challenge_id}"})
    
    #  WEBHOOK — call this from CTFd challenge plugins or external systems 
    @blueprint.route("/api/webhook/solve", methods=["POST"])
    def webhook_solve():
        """
        Webhook endpoint for solve notifications.
        Can be called by CTFd challenge plugins or external systems.
        
        Expected JSON:
        {
            "challenge_id": 123,
            "user_id": 456,
            "team_id": 789
        }
        """
        data = request.get_json(silent=True) or {}
        challenge_id = data.get("challenge_id")
        
        if not challenge_id:
            return jsonify({"success": False, "error": "challenge_id required"}), 400

        mappings = load_mappings()
        mapping  = mappings["mappings"].get(str(challenge_id))
        
        if not mapping:
            return jsonify({"success": True, "message": "No mapping for this challenge"})

        # Check replayable flag
        if not mapping.get("replayable", True):
            solve_count = Solves.query.filter_by(challenge_id=challenge_id).count()
            if solve_count > 1:
                logger.info(f"[ctf_city] Challenge #{challenge_id} not replayable — skipping")
                return jsonify({"success": True, "message": "Challenge not replayable"})

        logger.info(f"[ctf_city] Webhook solve for challenge #{challenge_id} — firing script")
        fire_scripts_for_challenge(challenge_id)
        
        return jsonify({"success": True, "message": "Script triggered"})

    # LIVE STATE 
    @blueprint.route("/api/live-state", methods=["GET"])
    @admins_only
    def live_state():
        mappings  = load_mappings()
        pis       = load_pis()
        chals     = Challenges.query.order_by(Challenges.id.asc()).all()
        chal_map  = {str(c.id): {"name": c.name, "category": c.category} for c in chals}

        enriched = []
        for chal_id, mapping in mappings["mappings"].items():
            info = chal_map.get(str(chal_id), {})
            enriched.append({
                "challenge_id":       int(chal_id),
                "challenge_name":     info.get("name", f"#{chal_id}"),
                "challenge_category": info.get("category", ""),
                "pi_id":              mapping.get("pi_id", ""),
                "enabled":            mapping.get("enabled", True),
                "replayable":         mapping.get("replayable", True),
                "has_script":         bool(mapping.get("script", "").strip()),
            })

        return jsonify({
            "success":    True,
            "updated_at": time.strftime("%H:%M:%S"),
            "pis":        pis["pis"],
            "mappings":   enriched,
        })

    app.register_blueprint(blueprint)

    logger.info("[ctf_city] Plugin loaded successfully")
    logger.info("[ctf_city] Admin page at /plugins/ctf_city/")
    logger.info("[ctf_city] To auto-trigger on solves, add a webhook to your challenges")
    logger.info("[ctf_city] Webhook URL: http://your-ctfd/plugins/ctf_city/api/webhook/solve")
