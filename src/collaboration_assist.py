"""Run collaboration record commands from any working directory."""
import sys

sys.dont_write_bytecode = True

from easyeda_assist.collaboration_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
