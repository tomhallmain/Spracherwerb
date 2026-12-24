"""Make your current blacklist the default one shipped with the app.

Edit the list in the app's Blacklist window first, and close the app before
running this. The previous default stays next to the new file as
blacklist_default.enc.bak.

    python scripts/update_default_blacklist.py --dry-run
"""

import argparse
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / "src")]

from Spracherwerb import blacklist as blacklist_module  # noqa: E402
from Spracherwerb.blacklist import Blacklist  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="report the changes and write nothing")
    args = parser.parse_args(argv)

    if Blacklist.uses_default():
        print("You have no blacklist of your own, so there is nothing to write.")
        return 1
    Blacklist.load()
    items = Blacklist.items()
    if not items:
        print("Your blacklist is empty; an empty default is not written.")
        return 1

    target = Path(blacklist_module.DEFAULT_BLACKLIST_FILE)
    if target.is_file():
        try:
            old = {item.string: item for item in Blacklist.read_default()}
        except Exception as e:
            print(f"The existing default could not be read: {e}")
            old = {}
    else:
        old = {}
    new = {item.string: item for item in items}
    print(f"Items: {len(new)}")
    print(f"Added: {len(new.keys() - old.keys())}")
    print(f"Removed: {len(old.keys() - new.keys())}")
    print(f"Changed: {sum(new[key] != old[key] for key in new.keys() & old.keys())}")
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0

    backup = target.with_name(target.name + ".bak")
    if target.is_file():
        shutil.copy2(target, backup)
    Blacklist.write_default(items)
    if Blacklist.read_default() != items:
        print(f"The file does not read back correctly. The previous default is {backup}.")
        return 1
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
