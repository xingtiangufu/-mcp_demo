#!/usr/bin/env python3
"""
Memory MCP Server — 将 tools/memory_tools.py 包装为标准 MCP Server
"""
import asyncio
import sys
import os

# 确保能找到 tools 模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types
from tools.memory_tools import (
    memory_save, memory_search, memory_get, memory_list, memory_delete,
    TOOLS_DEFINITION,
)

app = Server("memory-server")

_FN_MAP = {
    "memory_save":   memory_save,
    "memory_search": memory_search,
    "memory_get":    memory_get,
    "memory_list":   memory_list,
    "memory_delete": memory_delete,
}


@app.list_tools()
async def list_tools() -> list[types.Tool]:
    result = []
    for item in TOOLS_DEFINITION:
        fn = item["function"]
        result.append(types.Tool(
            name=fn["name"],
            description=fn["description"],
            inputSchema=fn["parameters"],
        ))
    return result


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    if name not in _FN_MAP:
        raise ValueError(f"未知工具: {name}")
    output = _FN_MAP[name](**arguments)
    return [types.TextContent(type="text", text=str(output))]


async def main():
    async with stdio_server() as (r, w):
        await app.run(r, w, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
