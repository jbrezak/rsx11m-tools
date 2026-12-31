"""A small raw telnet session to the target for the BP2 oracle scripts (login from target.env, secrets masked).

Where things are comes from the environment, so the scripts work from any directory:
  RSX_ROOT     the build-root (default ~/Source/build-root); its target.env holds TARGET_HOST/USER/PASSWORD
"""
import os
import pathlib
import re
import socket
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "tools"))
import rsxtest as R  # noqa: E402

ROOT = pathlib.Path(os.environ.get("RSX_ROOT", host.example() / "Source/build-root"))
env = {}
R.load_env_file(ROOT / "target.env", env)
cfg = R.Config(env, pathlib.Path("."))
red = R.Redactor(cfg.secrets())


class Raw:
    def __init__(s):
        s.s = socket.create_connection((cfg.host, 23), timeout=10)
        s.s.settimeout(2)
        s.wait(5)
        s.send("hel %s/%s" % (cfg.user, cfg.password))
        s.wait(30)

    def wait(s, t):
        end = time.time() + t
        buf = ""
        while time.time() < end:
            try:
                d = s.s.recv(4000).decode("latin1")
                buf += d
                if re.search(r"\n>$", buf.replace("\x00", "")):
                    break
            except socket.timeout:
                pass
        return buf

    def send(s, c):
        s.s.sendall((c + "\r").encode())

    def run(s, c, t=120):
        s.send(c)
        out = s.wait(t).replace("\x00", "").replace("\r", "")
        return red(out)

    def close(s):
        try:
            s.send("bye")
        except Exception:                      # noqa: BLE001
            pass
        s.s.close()
