"""Start the read-only EasyEDA Design Assist MCP stdio server."""
import sys

sys.dont_write_bytecode = True

from easyeda_assist.mcp_readonly import serve

if __name__ == "__main__":
    raise SystemExit(serve())
