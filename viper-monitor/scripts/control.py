"""One local request per systemd socket connection. Never interpret shell input."""
import json
import re
import subprocess
import sys

TUNNEL = re.compile(r"(?:ctunnel(?:-engine)?@|backpack-|paqet-)[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,100}\.service|paqet\.service")
SERVICES = {"ssh.service", "sshd.service", "fail2ban.service", "ufw.service", "caddy.service"}
RESERVED = {"backpack-monitor.service", "backpack-webui.service", "backpack-proxy.service",
            "paqet-relay.service", "paqet-auto-reset.service", "paqet-tunnel.service"}


def command(action, target):
    if not isinstance(target, str) or not isinstance(action, str):
        raise ValueError
    if action == "port" and re.fullmatch(r"[0-9]{5}", target) and 20000 <= int(target) <= 60000:
        return ["/usr/local/sbin/viper-monitor-set-port", target]
    unit = target
    if action == "service":
        verb, _, unit = target.partition(":")
        if verb not in ("start", "restart"):
            raise ValueError
    elif action not in ("restart-tunnel", "delete-tunnel"):
        raise ValueError
    if unit in RESERVED or not (TUNNEL.fullmatch(unit) or (action == "service" and unit in SERVICES)):
        raise ValueError
    return ["/usr/local/sbin/viper-monitor-ops", action, target]


def main():
    try:
        req = json.loads(sys.stdin.buffer.readline(512))
        args = command(req["action"], req["target"])
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=48,
                                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"})
        ok = result.returncode == 0
        message = "Completed" if ok else "Operation failed. Check service logs."
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        ok, message = False, "Operation rejected or unavailable."
    print(json.dumps({"ok": ok, "detail": message}), flush=True)


if __name__ == "__main__":
    main()
