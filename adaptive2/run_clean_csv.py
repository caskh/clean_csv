#!/usr/bin/python3 -S
import sys
from posix import execv


if __name__ == "__main__":
    directory = __file__.rpartition("/")[0] or "."
    executable = f"{directory}/clean_csv"
    try:
        execv(executable, [executable, *sys.argv[1:]])
    except OSError as error:
        print(f"run_clean_csv: {error}", file=sys.stderr)
        sys.exit(127 if isinstance(error, FileNotFoundError) else 126)
