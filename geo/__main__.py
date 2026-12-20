"""Command line: python -m geo weekly | sov | export"""
import logging
import sys

from .db import init_db
from .export import export
from .pipeline import Busy, execute, start_run


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command not in ("weekly", "sov", "export"):
        sys.exit(__doc__)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs URLs, which contain API keys
    init_db()
    if command != "export":
        try:
            run_id = start_run(command)
        except Busy as e:
            sys.exit(str(e))
        if run_id is None:
            print("This week's run is already complete. Nothing to do.")
        else:
            print("Run finished:", execute(run_id))
    export()


main()
