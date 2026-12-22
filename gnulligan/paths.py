"""Find Arena's log and card database through Steam's library list.

The log reports the install path as a Proton drive letter (e.g. ``S:/steamapps/...``),
which is not a Linux path, so everything here is derived from Steam's own
``libraryfolders.vdf`` instead.
"""

import glob
import os
import re

ARENA_APP_ID = "2141910"
LOG_SUBDIR = (
    "steamapps/compatdata/" + ARENA_APP_ID + "/pfx/drive_c/users/steamuser/"
    "AppData/LocalLow/Wizards Of The Coast/MTGA"
)
INSTALL_SUBDIR = "steamapps/common/MTGA"

STEAM_ROOTS = [
    "~/.local/share/Steam",
    "~/.steam/steam",
    "~/.steam/root",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
]


def steam_libraries():
    """Every Steam library folder listed by any Steam root, without duplicates."""
    libraries = []
    for root in STEAM_ROOTS:
        root = os.path.expanduser(root)
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        candidates = [root]
        if os.path.exists(vdf):
            with open(vdf, encoding="utf-8", errors="replace") as f:
                candidates += re.findall(r'"path"\s+"([^"]+)"', f.read())
        for path in candidates:
            real = os.path.realpath(path)
            if os.path.isdir(real) and real not in libraries:
                libraries.append(real)
    return libraries


def find_log_dir():
    for library in steam_libraries():
        path = os.path.join(library, LOG_SUBDIR)
        if os.path.isdir(path):
            return path
    return None


def find_archived_logs():
    """Arena's copy of each past session's log (MTGA_Data/Logs/Logs/UTC_Log - <date>.log)
    in every library's install, oldest first. Player.log only holds the last two."""
    found = []
    for library in steam_libraries():
        found += glob.glob(os.path.join(library, INSTALL_SUBDIR, "MTGA_Data/Logs/Logs", "UTC_Log*.log"))
    return sorted(found, key=os.path.getmtime)


def find_raw(prefix):
    """The newest MTGA_Data/Downloads/Raw/<prefix>_*.mtga in any library's install."""
    found = []
    for library in steam_libraries():
        pattern = os.path.join(
            library, INSTALL_SUBDIR, "MTGA_Data/Downloads/Raw", prefix + "_*.mtga"
        )
        found += glob.glob(pattern)
    if not found:
        return None
    return max(found, key=os.path.getmtime)


def find_card_db():
    return find_raw("Raw_CardDatabase")


def find_client_text():
    return find_raw("Raw_ClientLocalization")


def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    path = os.path.join(base, "gnulligan")
    os.makedirs(path, exist_ok=True)
    return path
