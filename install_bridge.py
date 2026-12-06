"""Install the bridge loader into Bespoke's scripts folder, pointing at this checkout's bridge/.

    python install_bridge.py [--user-data DIR]

Writes <Bespoke user data>/scripts/mcp_bridge.py: a short stub that imports
bridge/bespoke_mcp_bridge.py from here. Run it again only if this repo moves; edits to the bridge
need no reinstall. Bespoke's user data folder is Documents/BespokeSynth unless you moved it in
Bespoke's settings.
"""

import argparse
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent / "bridge"


def default_user_data() -> Path:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        # the real Documents folder, which OneDrive or a policy may have moved
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL
            return Path(buf.value) / "BespokeSynth"
    return Path.home() / "Documents" / "BespokeSynth"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-data", type=Path, default=None, help="Bespoke's user data folder")
    args = parser.parse_args()

    scripts = (args.user_data or default_user_data()) / "scripts"
    if not scripts.is_dir():
        print(f"No Bespoke scripts folder at {scripts}: start Bespoke once, or pass --user-data", file=sys.stderr)
        return 1
    stub = (BRIDGE_DIR / "bridge_stub.py").read_text(encoding="utf-8").replace("__MCP_DIR__", str(BRIDGE_DIR))
    target = scripts / "mcp_bridge.py"
    target.write_text(stub, encoding="utf-8", newline="\n")
    print(f"Installed {target} (bridge code: {BRIDGE_DIR / 'bespoke_mcp_bridge.py'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
