"""tests/probe_keyring_14_4_4.py: what the desktop keyring answers (review item 5a). Run it on Ubuntu, once.

Why: when a saved login cannot be deleted, the tool must tell "already gone"
from "still there", and it currently guesses from secret-tool's exit code and
error text. This probe records what secret-tool REALLY returns, unlocked and
locked, so the fix can be written from facts. It changes nothing you use:

  * it stores ONE login named "probe-<random>" under its own application
    name ("ytmusic-cli-probe"), never your real logins ("ytmusic-cli");
  * it deletes that login at the end, even if a step fails;
  * the stored value is random and is never printed.

Steps:
  A (unlocked): store, lookup present, lookup missing, clear missing,
     clear present, lookup after clear, clear again.
  B (locked):   the script asks you to LOCK your keyring (the login keyring
     in Passwords / Seahorse, or the command shown), then runs lookup and
     clear for a present and a missing name, with a 90-second limit each.
     It asks you to unlock again afterwards.

Output: the table is printed and saved to probe-keyring-report.txt in the
folder you run it from. Paste that file's contents back in the chat.

Run: python3 tests/probe_keyring_14_4_4.py      (as your normal account, not root)
"""
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

if not sys.platform.startswith("linux"):
    print("This probe is for Linux (Ubuntu). On a Mac, the Keychain is probed another way.")
    sys.exit(0)
if os.getuid() == 0:
    print("Run this as your normal account, not root.")
    sys.exit(1)

APP = "ytmusic-cli-probe"            # never the tool's real application name
NAME = "probe-" + secrets.token_hex(4)
LIMIT = 90.0                         # seconds per call (a locked keyring may ask for a password)
REPORT = Path("probe-keyring-report.txt")
rows: list[str] = []
tool = shutil.which("secret-tool")
if tool is None:
    print("secret-tool is not installed. Install it with: sudo apt install libsecret-tools")
    sys.exit(1)


def run(step: str, arguments: list[str], data: bytes = b"") -> tuple[int, bytes, bytes, float]:
    """Run secret-tool once and record its exit code, output sizes, stderr text and time."""
    start = time.monotonic()
    try:
        done = subprocess.run([tool, *arguments], input=data, capture_output=True, timeout=LIMIT, check=False)
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        code, out, err = -999, exc.stdout or b"", (exc.stderr or b"") + b"[probe: no answer within the limit]"
    took = time.monotonic() - start
    text = err.decode("utf-8", "replace").strip().replace("\n", " | ")[:300] or "(no stderr)"
    rows.append(f"{step:<34} exit={code:<5} stdout_bytes={len(out):<4} secs={took:5.1f}  stderr: {text}")
    return code, out, err, took


def lookup(step: str, name: str = NAME) -> tuple[int, bytes]:
    """Run `secret-tool lookup` for a name (the probe's own login by default); return (exit code, stdout)."""
    code, out, _err, _took = run(step, ["lookup", "application", APP, "login", name])
    return code, out


def clear(step: str, name: str = NAME) -> int:
    """Run `secret-tool clear` for a name; return its exit code."""
    code, _out, _err, _took = run(step, ["clear", "application", APP, "login", name])
    return code


value = secrets.token_hex(16)
try:
    print("A. UNLOCKED keyring")
    stored = run("A1 store probe login", ["store", "--label", f"{APP} probe {NAME}",
                                          "application", APP, "login", NAME], value.encode())
    code, out = lookup("A2 lookup present")
    rows.append(f"    A2 returned the stored value: {out.decode('utf-8', 'replace').strip() == value}")
    lookup("A3 lookup MISSING name", NAME + "-missing")
    clear("A4 clear MISSING name", NAME + "-missing")
    clear("A5 clear present")
    lookup("A6 lookup after clear")
    clear("A7 clear again (now missing)")

    print("\nB. LOCKED keyring")
    # Stored while unlocked, so the locked lookup has a present login to find.
    run("B0 store probe login (unlocked)", ["store", "--label", f"{APP} probe {NAME}",
                                            "application", APP, "login", NAME], value.encode())
    print("  Lock the login keyring now: open Passwords (or Seahorse), right-click 'Login' and choose Lock.")
    print("  (Or run: gdbus call --session --dest org.freedesktop.secrets --object-path /org/freedesktop/secrets "
          "--method org.freedesktop.Secret.Service.Lock \"[objectpath '/org/freedesktop/secrets/collection/login']\")")
    input("  Press Enter once the keyring is LOCKED ... ")
    lookup("B1 lookup present (LOCKED)")
    lookup("B2 lookup MISSING (LOCKED)", NAME + "-missing")
    clear("B3 clear MISSING (LOCKED)", NAME + "-missing")
    clear("B4 clear present (LOCKED)")
    print("  You may unlock the keyring now.")
finally:
    # Tidy: remove the probe's login whatever happened above.
    subprocess.run([tool, "clear", "application", APP, "login", NAME], capture_output=True,
                   timeout=LIMIT, check=False)

header = ["ytmusic-cli keyring probe (review item 5a)",
          f"secret-tool: {tool}",
          f"time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
          ""]
REPORT.write_text("\n".join(header + rows) + "\n", encoding="utf-8")
print("\n" + "\n".join(rows))
print(f"\nSaved to {REPORT.resolve()} . Paste that file's contents into the chat.")
