"""MCP (Model Context Protocol) integration.

server.py  – the Attendance MCP server (school tools for any MCP client)
http.py    – mounts it into the FastAPI app at /mcp (streamable HTTP)
"""

from app.mcp_server.server import SchoolMCP

__all__ = ["SchoolMCP"]
