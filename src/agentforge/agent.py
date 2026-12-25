"""Entry point of an agent container: `python -I -m agentforge.agent /work`."""

import asyncio
import sys
from pathlib import Path

from agentforge.agents.base import Cancelled, ModelDenied
from agentforge.agents.local_tools import LocalTools
from agentforge.agents.registry import default_registry
from agentforge.process.channel import AgentChannel, ChannelClosed, ContainerChannel
from agentforge.process.protocol import MAX_LINE, Start


async def serve(channel: AgentChannel, work: Path) -> None:
    """Runs the one agent this process exists for."""
    try:
        start = (await channel.receive()).payload

        if not isinstance(start, Start):
            return

        tools = LocalTools(
            work,
            start.toolsets,
            can_write=start.kind == "worker",
            seconds=start.command_seconds,
            max_output=start.output_bytes,
        )
        await default_registry().create(start, channel, tools).run(start.input)
    except (Cancelled, ChannelClosed, ModelDenied) as end:
        print(f"stopped: {end!r}", file=sys.stderr)
    finally:
        await channel.close()


async def _main(work: Path) -> None:
    reader = asyncio.StreamReader(limit=MAX_LINE)
    protocol = asyncio.StreamReaderProtocol(reader)
    await asyncio.get_running_loop().connect_read_pipe(lambda: protocol, sys.stdin)
    out = sys.stdout.buffer

    def write(line: bytes) -> None:
        out.write(line)
        out.flush()

    await serve(ContainerChannel(reader, write, out.flush), work)


if __name__ == "__main__":
    asyncio.run(_main(Path(sys.argv[1])))
