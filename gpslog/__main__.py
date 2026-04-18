"""`python -m gpslog` → run the daemon."""

from __future__ import annotations

from gpslog.daemon import main

if __name__ == "__main__":
    raise SystemExit(main())
