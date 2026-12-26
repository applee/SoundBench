"""Run with the optional SDK Python, under test_agent_service's disposable workstation."""

import asyncio
import json
import os
import ssl
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import jsonschema
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def connect(stdio, key):
    if stdio:
        cmd = StdioServerParameters(
            command=str(ROOT / "soundbench"),
            args=["mcp", "stdio", "--token-file", str(key)],
            env={
                k: v
                for k, v in os.environ.items()
                if k.startswith("SOUNDBENCH_") and k != "SOUNDBENCH_TOKEN"
            },
        )
        async with stdio_client(cmd) as (r, w), ClientSession(r, w) as session:
            yield session
        return
    url = json.loads(Path("soundbench.json").read_text())["url"]
    tls = ssl.create_default_context(cafile="soundbench.crt")
    async with httpx.AsyncClient(
        verify=tls, trust_env=False, headers={"Authorization": "Bearer " + key.read_text().strip()}
    ) as c:
        async with (
            streamable_http_client(url, http_client=c) as (r, w, _),
            ClientSession(r, w) as session,
        ):
            yield session


async def exercise(stdio, scope):
    key = Path(scope + ".token").absolute()
    async with connect(stdio, key) as session:
        info = await session.initialize()
        assert info.serverInfo.name == "SoundBench"
        assert len((await session.list_resources()).resources) == 1
        for _ in range(3):
            docs = await session.list_tools()
            names = {t.name for t in docs.tools}
            assert ("soundbench_create_project" in names) == (scope == "studio")
            assert ("soundbench_search_library" in names) == (scope == "studio")
            assert ("soundbench_generate_voice" in names) == (scope == "studio")
            result = await session.call_tool("soundbench_list_projects", {})
            assert result.structuredContent["scope"] == scope
            assert json.loads(result.content[0].text) == result.structuredContent
        for tool in docs.tools:
            jsonschema.Draft202012Validator.check_schema(tool.inputSchema)
        outcome = await session.call_tool("soundbench_get_asset", dict(project="剧场", id="../"))
        assert outcome.isError
        if scope == "read":
            result = await session.call_tool("soundbench_create_project", dict(project="禁止"))
            assert result.isError
        else:
            created = await session.call_tool("soundbench_create_project", dict(project="通关"))
            assert not created.isError
            assert created.structuredContent["project"] == "通关"
        res = await session.read_resource((await session.list_resources()).resources[0].uri)
        assert json.loads(res.contents[0].text)["scope"] == scope


async def main():
    async with asyncio.timeout(35):
        await asyncio.gather(exercise(True, "read"), exercise(False, "read"), exercise(False, "studio"))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
