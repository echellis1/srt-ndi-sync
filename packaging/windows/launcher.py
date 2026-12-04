"""SrtSync.exe: start the bundled app and open the admin page.

Built into a small .exe with PyInstaller. It runs the portable Python next to it
(python\\python.exe -m srtsync), so GStreamer and the app stay as plain files
in the folder and nothing is installed. config.json is kept in this folder.
Extra arguments are passed through, e.g. SrtSync.exe --port 8090.
"""
import os
import subprocess
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    python = os.path.join(here, "python", "python.exe")
    if not os.path.exists(python):
        print(f"Can't find {python}. Keep SrtSync.exe inside the unzipped SrtSync folder.")
        input("Press Enter to close.")
        return 1
    args = [python, "-m", "srtsync", "--config", os.path.join(here, "config.json"), "--open", *sys.argv[1:]]
    try:
        code = subprocess.call(args, cwd=here)
    except KeyboardInterrupt:
        code = 0
    if code not in (0, 3221225786):  # 0xC000013A = closed with Ctrl+C
        input(f"SRT NDI Sync stopped (exit code {code}). Press Enter to close.")
    return code


if __name__ == "__main__":
    sys.exit(main())
