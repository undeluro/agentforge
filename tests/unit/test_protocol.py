import asyncio

import pytest

from agentforge.process.channel import ContainerChannel
from agentforge.process.protocol import MAX_LINE, MessageType, ProtocolMessage, Submit, Text
from agentforge.security.errors import ProtocolViolation


def test_message_survives_the_line_format() -> None:
    m = ProtocolMessage(MessageType.SUBMIT, Submit(data={"summary": "ключ\n\u2028"}))

    assert m.to_line().count(b"\n") == 1
    assert ProtocolMessage.parse(m.to_line()) == m


@pytest.mark.parametrize(
    "line",
    [
        b"",
        b"not json",
        b"[]",
        b'{"type": "submit"}',
        b'{"type": "reboot", "payload": {}}',
        b'{"type": "tool_call", "payload": {"name": "x", "arguments": "text"}}',
        b"[" * 100_000,
        b"\xff\xfe",
    ],
)
def test_malformed_lines_are_violations(line: bytes) -> None:
    with pytest.raises(ProtocolViolation):
        ProtocolMessage.parse(line)


def test_too_long_message_is_not_sent() -> None:
    with pytest.raises(ProtocolViolation):
        ProtocolMessage(MessageType.PROGRESS, Text(text="x" * MAX_LINE)).to_line()


async def test_too_long_line_is_a_violation() -> None:
    reader = asyncio.StreamReader(limit=MAX_LINE)
    reader.feed_data(b"x" * (MAX_LINE * 2 + 2) + b"\n")
    channel = ContainerChannel(reader, lambda _: None, lambda: None)

    with pytest.raises(ProtocolViolation):
        await channel.receive()
