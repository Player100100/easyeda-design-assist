"""Register and maintain project expert agents with the Python standard library."""
import sys

sys.dont_write_bytecode = True

from easyeda_assist.agent_registry import main

if __name__ == "__main__":
    raise SystemExit(main())
