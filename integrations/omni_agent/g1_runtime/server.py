# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Local body/1 transport. Slow observers never block HMI renewal or the stop link."""

import asyncio
import json
import time

from .body import Refusal


class Server:
    def __init__(self, body):
        self.body = body
        self.peers = {}
        body.emit = self.emit

    @staticmethod
    def write(writer, **msg):
        if writer.transport.get_write_buffer_size() > 256 * 1024:
            writer.transport.abort()
            return
        try:
            writer.write((json.dumps(dict(v=1, **msg), ensure_ascii=False) + "\n").encode())
        except ConnectionError:
            writer.transport.abort()

    def emit(self, name, data):
        for peer in self.peers:
            self.peers[peer] += 1
            self.write(
                peer,
                type="event",
                seq=self.peers[peer],
                name=name,
                data=data,
                stamp_ns=time.monotonic_ns(),
                clock_domain="monotonic",
            )

    async def serve(self, reader, writer):
        self.peers[writer] = 0
        try:
            self.write(
                writer,
                type="hello",
                seq=0,
                stamp_ns=time.monotonic_ns(),
                clock_domain="monotonic",
                data=dict(protocol=1, contract="body/1", state=self.body.state(), capabilities=self.body.caps),
            )
            while line := await reader.readline():
                cmd = json.loads(line)
                if (
                    not isinstance(cmd, dict)
                    or cmd.get("v") != 1
                    or cmd.get("type") != "cmd"
                    or not isinstance(cmd.get("id"), str)
                    or not isinstance(cmd.get("args"), dict)
                ):
                    break
                try:
                    result = await self.body.command(writer, cmd["name"], cmd["args"])
                    self.write(writer, type="reply", id=cmd["id"], ok=True, code="ok", message="", data=result)
                except Refusal as exc:
                    self.write(writer, type="reply", id=cmd["id"], ok=False, code=str(exc), message=str(exc), data={})
                await asyncio.wait_for(writer.drain(), 0.5)
        except (ConnectionError, TimeoutError, ValueError, KeyError, TypeError):
            pass
        finally:
            self.peers.pop(writer)
            self.body.disconnect(writer)
            writer.close()

    def close(self):
        for writer in self.peers:
            writer.close()


async def operator_stop(path):
    """Use a fresh connection, independent of Core, ASR, chat and the control lease."""
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            hello = json.loads(await reader.readline())
            if hello["type"] != "hello" or hello["data"]["contract"] != "body/1":
                raise ConnectionError("本体协议不匹配")
            Server.write(writer, type="cmd", id="stop", name="stop", args={"reason": "operator"})
            await writer.drain()
            while line := await reader.readline():
                msg = json.loads(line)
                if msg["type"] == "reply" and msg["id"] == "stop" and msg["ok"]:
                    return msg["data"]
            raise ConnectionError("未收到停止回执")
        finally:
            writer.close()
