"""gnulligan: follow Arena's Player.log and serve a stats dashboard on localhost."""

import argparse
import os
import sys
import threading
import webbrowser

from . import paths, server


def main():
    parser = argparse.ArgumentParser(prog="gnulligan", description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--log-dir", help="folder holding Player.log (default: found via Steam)")
    parser.add_argument("--db", help="stats database (default: ~/.local/share/gnulligan/gnulligan.db)")
    parser.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    args = parser.parse_args()

    log_dir = args.log_dir or paths.find_log_dir()
    if not log_dir or not os.path.isdir(log_dir):
        sys.exit("Arena's log folder was not found in any Steam library; pass --log-dir.")
    card_db = paths.find_card_db()
    if not card_db:
        sys.exit("Arena's card database (Raw_CardDatabase_*.mtga) was not found.")
    db_path = args.db or os.path.join(paths.data_dir(), "gnulligan.db")

    app = server.App(log_dir, db_path, card_db, paths.find_client_text(),
                     archives=paths.find_archived_logs())
    threading.Thread(target=app.run, daemon=True).start()
    url = "http://%s:%d/" % (args.host, args.port)
    print("gnulligan: reading", log_dir, flush=True)
    print("gnulligan: dashboard at", url, flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve(app, args.host, args.port)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
