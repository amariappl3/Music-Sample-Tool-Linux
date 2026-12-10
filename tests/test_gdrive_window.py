"""tests/test_gdrive_window.py: the `transfer` command, the default Drive folder, and the window's Settings field (M4).

Covers:
  1. `transfer` parses --status/--log/--stop (exclusive), dispatches to the same functions as `download --status/--log/--stop`
     and needs no sign-in banner; help topic exists;
  2. default Drive folder: unset -> None; set/forget; other keys in gdrive.json kept; file private (0600); bad names
     refused (empty after strip is "forget", `/`, control characters, too long); a damaged or wrong-typed file is an
     error, never "unset";
  3. `gdrive folder` (show, set, --clear, --json) and `gdrive upload` using the saved folder, an explicit
     --remote-folder winning;
  4. the Settings dialog shows the saved folder, saves it on OK, refuses a bad one without closing, empty forgets it.

SAFE ON YOUR OWN MACHINE: throw-away HOME, Qt offscreen, no network.
Run: python3 tests/test_gdrive_window.py   (prints PASS/FAIL; exit = number of failures)
"""
import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = Path(tempfile.mkdtemp(prefix="t-gwin-"))
for sub in ("run", "cfg", "lib"):
    (_TMP / sub).mkdir(mode=0o700)
os.environ.update(HOME=str(_TMP), XDG_CONFIG_HOME=str(_TMP / "cfg"), XDG_RUNTIME_DIR=str(_TMP / "run"))
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([sys.argv[0]])
constants = importlib.import_module("ytmusic_cli.constants")
gdrive_auth = importlib.import_module("ytmusic_cli.gdrive_auth")
commands_gdrive = importlib.import_module("ytmusic_cli.commands_gdrive")
commands_download = importlib.import_module("ytmusic_cli.commands_download")
cli = importlib.import_module("ytmusic_cli.cli")
help_text = importlib.import_module("ytmusic_cli.help_text")
settings_module = importlib.import_module("ytmusic_gui.settings")
Err = constants.YTMusicWrapperError
fails: list[str] = []


def check(name, cond, detail=""):
    """Print PASS or FAIL for one named check."""
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not detail else f"  [{detail}]"), flush=True)
    if not cond:
        fails.append(name)


def raises(fn, *a, **k):
    """The YTMusicWrapperError `fn` raises, or None."""
    try:
        fn(*a, **k)
    except Err as exc:
        return exc
    return None


parser = cli._build_parser()
# ---- 1. transfer
for argv, attr in ((["transfer"], None), (["transfer", "--status"], "status"), (["transfer", "--stop"], "stop"),
                   (["transfer", "--log", "7"], "job_log")):
    ns = parser.parse_args(argv)
    check(f"1a parse {argv}", ns.command == "transfer" and (attr is None or bool(getattr(ns, attr))))
with contextlib.redirect_stderr(io.StringIO()):
    try:
        parser.parse_args(["transfer", "--stop", "--status"])
        both = False
    except SystemExit:
        both = True
check("1b --status and --stop together are refused", both)
calls = []
commands_download._cmd_download_status = lambda j, o=None: calls.append(("status", o)) or 0
commands_download._cmd_download_stop = lambda j: calls.append(("stop",)) or 0
commands_download._cmd_download_log = lambda n, j: calls.append(("log", n)) or 0
for argv in (["transfer"], ["transfer", "--stop"], ["transfer", "--log", "7"]):
    commands_download._cmd_transfer(parser.parse_args(argv), False)
check("1c dispatch: default is status, then stop, then log 7", [c[0] for c in calls] == ["status", "stop", "log"] and calls[2] == ("log", 7), str(calls))
check("1d the help topic exists and names the three actions", all(w in help_text.HELP_TOPICS["transfer"] for w in ("--status", "--log", "--stop")))

# ---- 2. default folder
check("2a unset -> None", gdrive_auth.default_folder() is None)
gdrive_auth.set_default_folder("  Music Backup ")
check("2b set is trimmed and read back", gdrive_auth.default_folder() == "Music Backup")
path = gdrive_auth.settings_path()
check("2c the settings file is private (0600)", path.stat().st_mode & 0o777 == 0o600)
data = json.loads(path.read_text())
data["client_file"] = "/x/y.json"
path.write_text(json.dumps(data))
gdrive_auth.set_default_folder("Other")
check("2d other keys survive a change", json.loads(path.read_text()) == {"client_file": "/x/y.json", "folder": "Other"})
for label, bad in (("slash", "a/b"), ("newline", "a\nb"), ("control", "a\x07b"), ("too long", "x" * 201)):
    err = raises(gdrive_auth.set_default_folder, bad)
    check(f"2e refused: {label}", err is not None and gdrive_auth.default_folder() == "Other", str(err))
gdrive_auth.set_default_folder("   ")
check("2f blank forgets it and keeps other keys", gdrive_auth.default_folder() is None and json.loads(path.read_text()) == {"client_file": "/x/y.json"})
path.write_text('{"folder": 5}')
check("2g a wrong-typed value is an error, not 'unset'", raises(gdrive_auth.default_folder) is not None)
path.write_text("{broken")
check("2h a damaged file is an error", raises(gdrive_auth.default_folder) is not None
      and raises(gdrive_auth.set_default_folder, "X") is not None and path.read_text() == "{broken")
path.unlink()

# ---- 3. gdrive folder + upload default
def run(argv):
    """Run a gdrive command; (exit code, stdout)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = commands_gdrive._cmd_gdrive(parser.parse_args(argv), "--json" in argv)
    return code, buf.getvalue()


code, out = run(["gdrive", "folder"])
check("3a show with nothing saved names the built-in folder", code == 0 and constants.GDRIVE_DEFAULT_FOLDER in out and "built-in" in out, out)
code, out = run(["gdrive", "folder", "Tunes"])
check("3b set", code == 0 and "'Tunes'" in out and gdrive_auth.default_folder() == "Tunes", out)
code, out = run(["gdrive", "folder", "--clear"])
check("3c clear", code == 0 and gdrive_auth.default_folder() is None, out)
gdrive_auth.set_default_folder("Tunes")
gdrive_auth.status = lambda: gdrive_auth.SignInInfo(True, "a@b.c", constants.GDRIVE_SCOPE, None, False)
lib = _TMP / "lib"
song = lib / "s.mp3"
song.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x01" * 400)
song.chmod(0o600)
ns = parser.parse_args(["gdrive", "upload", str(song)])
commands_gdrive._prepare_upload(ns, lib)
check("3d upload without --remote-folder uses the saved folder", ns.remote_folder == "Tunes")
ns = parser.parse_args(["gdrive", "upload", str(song), "--remote-folder", "Explicit"])
commands_gdrive._prepare_upload(ns, lib)
check("3e an explicit --remote-folder wins", ns.remote_folder == "Explicit")

# ---- 4. the Settings dialog
dialog = settings_module.SettingsDialog(settings_module.WindowSettings())
check("4a the dialog shows the saved folder", dialog.drive_folder.text() == "Tunes")
dialog.drive_folder.setText("Changed")
dialog._ok()
check("4b OK saves it", gdrive_auth.default_folder() == "Changed" and dialog.result() == 1)
dialog = settings_module.SettingsDialog(settings_module.WindowSettings())
dialog.drive_folder.setText("bad/name")
dialog._ok()
check("4c a bad name is refused, the dialog stays open and says why, the old value stays",
      dialog.result() == 0 and "Not saved" in dialog.problem.text() and gdrive_auth.default_folder() == "Changed")
dialog = settings_module.SettingsDialog(settings_module.WindowSettings())
dialog.drive_folder.setText("")
dialog._ok()
check("4d empty forgets it", gdrive_auth.default_folder() is None)

print()
print("all passed" if not fails else f"{len(fails)} FAILED: " + "; ".join(fails))
shutil.rmtree(_TMP, ignore_errors=True)
sys.exit(len(fails))
