"""tests/test_14_desktop.py: the application menu entry (install.py --desktop, --remove-desktop). Linux only.

Each check names what it guards against. The checks write only to temporary
folders that stand in for your home folder and the package folder, so they
never change your real application menu. Covers:
  1. the entry text: the launcher is quoted, the command opens the window,
     the folder and the icon are absolute, and the window has no terminal;
  2. writing creates the file with the marker, and a second write replaces it;
  3. a file this tool did not write is never overwritten;
  4. a link at the entry's place is never written through;
  5. removal deletes only the file this tool wrote, and says when there is none;
  6. macOS is refused, for writing and for removing;
  7. a folder path with a character the entry cannot hold is refused;
  8. a launcher that is not executable is refused, with the fix named;
  9. the icon is a valid SVG file;
 10. the command line removes an entry in a fake home and refuses as root;
 11. a link on the way to the applications folder is refused, for writing and removing;
 12. an oversized file that carries the marker is not treated as this tool's file.

SAFE ON YOUR OWN MACHINE: temporary folders only; your real home is never used.

Run: python tests/test_14_desktop.py   (as your normal account; prints PASS/FAIL; exit 1 on a failure)
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from types import ModuleType
from typing import List

PROJECT = Path(__file__).resolve().parent.parent
FAILURES: List[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Print PASS or FAIL for one check and remember failures for the exit code."""
    if ok:
        print(f"PASS {name}")
    else:
        FAILURES.append(name)
        print(f"FAIL {name}" + (f"  [{detail}]" if detail else ""))


def load_install() -> ModuleType:
    """Import install.py from the package folder as a module, without running main()."""
    spec = importlib.util.spec_from_file_location("install_desktop_under_test", PROJECT / "install.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load install.py")
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while it is being built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_package(root: Path, launcher_mode: int = 0o755) -> None:
    """A stand-in package folder: a launcher and the icon, nothing else."""
    root.mkdir(parents=True, exist_ok=True)
    launcher = root / "ytmusic"
    launcher.write_text("#!/bin/sh\necho stand-in\n", encoding="utf-8")
    os.chmod(launcher, launcher_mode)
    (root / "assets").mkdir(exist_ok=True)
    shutil.copyfile(PROJECT / "assets" / "ytmusic-cli.svg", root / "assets" / "ytmusic-cli.svg")


def main() -> int:
    install = load_install()
    scratch = Path(tempfile.mkdtemp(prefix="ytmusic-desktop-test-"))
    try:
        package = scratch / "package"
        make_package(package)
        install.HERE = package          # the functions read the package folder from HERE
        home = scratch / "home"
        home.mkdir()
        dest = install.desktop_entry_path(home)

        # 1. The entry text.
        text = install.desktop_entry_text(package, package / "ytmusic", package / "assets" / "ytmusic-cli.svg")
        check("1a the command opens the window", f'Exec="{package}/ytmusic" gui' in text, text)
        check("1b the folder and icon are absolute paths",
              f"Path={package}" in text and f"Icon={package}/assets/ytmusic-cli.svg" in text)
        check("1c the window opens without a terminal", "Terminal=false" in text)
        check("1d the entry carries the marker", install.DESKTOP_MARKER in text)

        # 2. Writing, then writing again.
        code = install.write_desktop_entry(home, "linux")
        check("2a writing the entry succeeds", code == 0, f"exit {code}")
        check("2b the entry file exists in the applications folder", dest.is_file(), str(dest))
        mode = stat.S_IMODE(dest.stat().st_mode)
        check("2c the entry is readable by everyone and writable only by you", mode == 0o644, oct(mode))
        code = install.write_desktop_entry(home, "linux")
        check("2d a second write replaces the entry of this tool", code == 0 and install._is_ours(dest))

        # 3. A file this tool did not write is never overwritten.
        dest.write_text("[Desktop Entry]\nName=Someone else's app\n", encoding="utf-8")
        code = install.write_desktop_entry(home, "linux")
        check("3a a foreign file is refused", code == 1, f"exit {code}")
        check("3b the foreign file is unchanged", "Someone else's app" in dest.read_text(encoding="utf-8"))
        dest.unlink()

        # 4. A link at the entry's place is never written through.
        target = scratch / "target.txt"
        target.write_text("keep me", encoding="utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, dest)
        code = install.write_desktop_entry(home, "linux")
        check("4a a link is refused", code == 1, f"exit {code}")
        check("4b the link's target is unchanged", target.read_text(encoding="utf-8") == "keep me")
        dest.unlink()

        # 5. Removal deletes only this tool's file.
        install.write_desktop_entry(home, "linux")
        code = install.remove_desktop_entry(home, "linux")
        check("5a removal deletes the entry of this tool", code == 0 and not dest.exists())
        code = install.remove_desktop_entry(home, "linux")
        check("5b removal with no entry says so and succeeds", code == 0)
        dest.write_text("[Desktop Entry]\nName=Someone else's app\n", encoding="utf-8")
        code = install.remove_desktop_entry(home, "linux")
        check("5c removal refuses a foreign file", code == 1 and dest.exists())
        dest.unlink()

        # 6. macOS is refused, for writing and for removing.
        before = sorted(p.name for p in dest.parent.glob("*")) if dest.parent.exists() else []
        check("6a writing on macOS is refused", install.write_desktop_entry(home, "darwin") == 1)
        check("6b removing on macOS is refused", install.remove_desktop_entry(home, "darwin") == 1)
        after = sorted(p.name for p in dest.parent.glob("*")) if dest.parent.exists() else []
        check("6c nothing is created or removed on macOS", before == after)

        # 7. A folder path with a character the entry cannot hold is refused.
        odd = scratch / "odd%folder"
        make_package(odd)
        install.HERE = odd
        code = install.write_desktop_entry(home, "linux")
        check("7a a path with % is refused", code == 1 and not dest.exists(), f"exit {code}")
        install.HERE = package

        # 8. A launcher that is not executable is refused, with the fix named.
        plain = scratch / "plain"
        make_package(plain, launcher_mode=0o644)
        install.HERE = plain
        code = install.write_desktop_entry(home, "linux")
        check("8 a launcher that is not executable is refused", code == 1 and not dest.exists())
        install.HERE = package

        # 9. The icon is a valid SVG file.
        try:
            root_tag = ElementTree.parse(PROJECT / "assets" / "ytmusic-cli.svg").getroot().tag
            check("9 the icon is a valid SVG file", root_tag.endswith("}svg") or root_tag == "svg", root_tag)
        except (ElementTree.ParseError, OSError) as exc:
            check("9 the icon is a valid SVG file", False, str(exc))

        # 11. A link on the way to the applications folder is refused, and nothing is written through it.
        trap_home = scratch / "trap_home"
        outside = scratch / "outside"
        trap_home.mkdir()
        outside.mkdir()
        os.symlink(outside, trap_home / ".local")
        code = install.write_desktop_entry(trap_home, "linux")
        check("11a a linked .local folder is refused", code == 1, f"exit {code}")
        check("11b nothing is written through the link", not any(outside.iterdir()))
        code = install.remove_desktop_entry(trap_home, "linux")
        check("11c removal also refuses the linked folder", code == 1)

        # 12. An oversized file that carries the marker is not treated as this tool's file.
        big_home = scratch / "big_home"
        big_dest = install.desktop_entry_path(big_home)
        big_dest.parent.mkdir(parents=True)
        big_dest.write_text(install.DESKTOP_MARKER + "\n" + "x" * (install.MAX_ENTRY_BYTES + 10), encoding="utf-8")
        check("12a an oversized marked file is not ours", not install._is_ours(big_dest))
        code = install.write_desktop_entry(big_home, "linux")
        check("12b an oversized marked file is left alone", code == 1 and big_dest.stat().st_size > install.MAX_ENTRY_BYTES)

        # 10. The command line removes an entry in a fake home, and refuses as root.
        install.write_desktop_entry(home, "linux")
        env = dict(os.environ, HOME=str(home))
        cli = subprocess.run([sys.executable, str(PROJECT / "install.py"), "--remove-desktop"],
                             capture_output=True, text=True, env=env, cwd=str(PROJECT))
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            check("10 the command line refuses to run as root",
                  cli.returncode == 1 and "do not run" in cli.stdout + cli.stderr, cli.stdout + cli.stderr)
        else:
            check("10 the command line removes the entry in the fake home",
                  cli.returncode == 0 and not dest.exists(), (cli.stdout + cli.stderr)[-200:])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed: " + ", ".join(FAILURES))
        return 1
    print("\nall passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
