"""What is in the trash, and how to put it back. Close Earth Explorer first.

    uv run --directory src/backend python -m earth_explorer.store trash
    uv run --directory src/backend python -m earth_explorer.store restore <move_id>
"""

import sys
from datetime import datetime

from earth_explorer import paths
from earth_explorer.assets import AssetStore
from earth_explorer.settings import AppError


def main(arguments: list[str]) -> int:
    if arguments not in (["trash"],) and not (len(arguments) == 2 and arguments[0] == "restore"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        lock = paths.hold_lock(wait=0)
    except AppError as error:
        print(error, file=sys.stderr)
        return 1
    try:
        store = AssetStore()
        try:
            if arguments[0] == "trash":
                moves = store.in_trash()
                if not moves:
                    print("Nothing in the trash can be restored.")
                for move in moves:
                    what = "the whole " + move["kind"] if move["whole_asset"] else f"version {move['number']}"
                    moved = datetime.fromisoformat(move["moved"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
                    print(f"{move['move_id']}  {moved}  {move['title']}, {what}")
            else:
                asset = store.restore(arguments[1])
                print(f"Restored “{asset['title']}”.")
        finally:
            store.close()
    except AppError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
