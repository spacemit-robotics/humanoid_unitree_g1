# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Local body/1 transport. Slow observers never block HMI renewal or the stop link."""

import asyncio
import json
from pathlib import Path
import time

import aiohttp

from .body import Refusal
from .compat import timeout
from .operator import Rejected


class Server:
    def __init__(self, body):
        self.body = body
        self.peers = {}
        self.pending_stops = set()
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
                if cmd.get("name") == "stop":
                    self.pending_stops.add(writer)
                try:
                    result = await self.body.command(writer, cmd["name"], cmd["args"])
                    self.write(writer, type="reply", id=cmd["id"], ok=True, code="ok", message="", data=result)
                except Refusal as exc:
                    self.write(writer, type="reply", id=cmd["id"], ok=False, code=str(exc), message=str(exc), data={})
                await asyncio.wait_for(writer.drain(), 0.5)
                self.pending_stops.discard(writer)
        except (ConnectionError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
            # close() alone waits for an unread backlog and can leave the peer alive.
            writer.transport.abort()
        finally:
            self.pending_stops.discard(writer)
            self.peers.pop(writer, None)
            self.body.disconnect(writer)
            writer.close()

    async def flush_stops(self):
        # The stop handler may be waiting for idle when the supervisor sees the latch.
        async with timeout(1):
            while self.pending_stops:
                await asyncio.sleep(0.01)

    def close(self):
        for writer in self.peers:
            writer.close()


async def operator_stop(path):
    """Use a fresh connection, independent of Core, ASR, chat and the control lease."""
    async with timeout(3):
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


async def local_control(path, body, environment, *, arm_navigation=None, reload_places=None, places_file=None,
                        endpoint=None):
    """Private operator socket. No authorization operation exists on body/1.

    It is the same for every site, so a navigation session tells which place file and robot it uses.
    """
    async def handle(reader, writer):
        try:
            command = await asyncio.wait_for(reader.readline(), 1)
            try:
                if command == b"unlock\n":
                    await body.authorize(True)
                elif command == b"arm_navigation\n":
                    if arm_navigation is None:
                        raise Rejected("当前不是导航会话")
                    await arm_navigation()
                elif command == b"reload_places\n":
                    if reload_places is None:
                        raise Rejected("当前不是导航会话")
                    await reload_places()
                elif command == b"disarm\n":
                    await body.authorize(False)
                elif command != b"status\n":
                    return
                result = dict(environment=environment, policy=body.policy, owner=body.op.status["owner"],
                              state=body.state(), feedback=body.op.measurements(), capabilities=body.caps)
                if places_file:
                    result.update(places_file=str(Path(places_file).resolve()), endpoint=endpoint)
            except Rejected as exc:
                result = dict(error=str(exc))
            except (OSError, KeyError, ValueError, asyncio.TimeoutError, aiohttp.ClientError) as exc:
                result = dict(error=f"运控服务没有正常回应（{type(exc).__name__} {exc}）")
            writer.write((json.dumps(result, ensure_ascii=False) + "\n").encode())
            await asyncio.wait_for(writer.drain(), 1)
        except (ConnectionError, asyncio.TimeoutError, ValueError):
            pass
        finally:
            writer.close()

    return await asyncio.start_unix_server(handle, path=path, limit=64)


async def local_command(path, command):
    async with timeout(2):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            writer.write((command + "\n").encode())
            await writer.drain()
            line = await reader.readline()
            if not line:
                raise Rejected("会话没有回应，可能正在退出")
            reply = json.loads(line)
            if "error" in reply:
                raise Rejected(reply["error"])
            return reply
        finally:
            writer.close()
