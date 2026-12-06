"""Entry point for the one-file ControlMyPhone app built with PyInstaller.

Double-click  -> friendly setup page in the browser
`serve`       -> MCP server for AI apps (Claude Desktop, Claude Code, Cursor...)
"""
import sys

from controlmyphone.cli import main

if __name__ == "__main__":
    sys.exit(main())
