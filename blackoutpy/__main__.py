"""Module entrypoint for `python -m blackoutpy`."""

from blackoutpy.cli import main
from blackoutpy.limits import set_hard_exit


if __name__ == "__main__":
    set_hard_exit(True)
    raise SystemExit(main())
