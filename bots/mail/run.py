"""Supervisor for the three loopback-first processes; systemd restarts on failure."""
import os,subprocess,sys,time,signal
def main():
    children=[]
    stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
    for sig in (signal.SIGTERM,signal.SIGINT): signal.signal(sig,stop)
    try:
        for name in ("bot.py","smtp_receiver.py","webapp.py","gateway.py"):
            children.append(subprocess.Popen([sys.executable,name]))
        while not stopping:
            if any(p.poll() is not None for p in children): return 1
            time.sleep(.5)
    finally:
        for p in children:
            if p.poll() is None: p.terminate()
        for p in children:
            try: p.wait(timeout=8)
            except subprocess.TimeoutExpired: p.kill();p.wait()
    return 0
if __name__=="__main__": sys.exit(main())
