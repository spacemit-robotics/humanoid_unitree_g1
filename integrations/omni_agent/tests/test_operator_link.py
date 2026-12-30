# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""The connections around the body: a broken HMI link, and errors on the local operator socket."""

import json
from pathlib import Path
import tempfile
import unittest

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from g1_runtime.operator import NEUTRAL_S, Operator, Rejected, connect
from g1_runtime.server import local_command, local_control
from navigation_fixture import NavigationHmi, fixture


class Link(unittest.IsolatedAsyncioTestCase):
    async def test_a_closed_link_ends_the_session_as_a_lost_one(self):
        async def serve(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.receive()
            await ws.close()
            return ws

        app = web.Application()
        app.router.add_get("/", serve)
        async with TestServer(app) as server, aiohttp.ClientSession() as client:
            operator = Operator(await client.ws_connect(server.make_url("/")), "real")
            with self.assertRaisesRegex(ConnectionError, "断开"):
                await operator.request("status")
            body, hmi, _ = fixture()
            self.addCleanup(body.close)
            await body.arm_navigation()
            hmi.refresh = lambda: operator.request("status")
            await body.poll()
        self.assertEqual(body.latch["reason"], "control_lost")

    async def test_a_link_remembers_which_robot_it_reaches(self):
        hmi = NavigationHmi()

        async def serve(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for message in ws:
                call = json.loads(message.data)
                data = dict(catalog=hmi.catalog, status=hmi.status)
                await ws.send_json(dict(v=1, id=call["id"], ok=True, data=data))
            return ws

        app = web.Application()
        app.router.add_get("/api/v1/ws", serve)
        async with TestServer(app) as server, aiohttp.ClientSession() as client:
            with tempfile.TemporaryDirectory() as folder:
                path, address = Path(folder) / "connection.json", str(server.make_url("/"))
                path.write_text(json.dumps(dict(endpoint=address, navigation_token="n")))
                operator = await connect(client, path, hmi.environment, navigation=True)
                await operator.ws.close()
        self.assertEqual(operator.endpoint + "/", address)

    async def test_the_operator_learns_why_a_command_failed(self):
        class Broken:
            error = None

            async def authorize(self, enable):
                raise self.error

        body = Broken()
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = Path(folder) / "operator.sock"
            server = await local_control(path, body, "real")
            for body.error, text in ((aiohttp.ClientConnectionError("refused"), "refused"),
                                     (FileNotFoundError("connection.json"), "connection.json"),
                                     (TimeoutError(), "TimeoutError"), (Rejected("请先站稳"), "^请先站稳$")):
                with self.assertRaisesRegex(Rejected, text):
                    await local_command(path, "unlock")
            with self.assertRaisesRegex(Rejected, "没有回应"):
                await local_command(path, "unknown")
            server.close()

    async def test_a_connection_without_the_operator_token_cannot_grant(self):
        with tempfile.TemporaryDirectory() as folder:
            operator = Operator(None, "real")
            operator.connection_file = Path(folder) / "connection.json"
            operator.connection_file.write_text(json.dumps({"endpoint": "ws://hmi", "voice_token": "v"}))
            with self.assertRaisesRegex(Rejected, "token"):
                await operator.grant()

    async def test_one_quiet_snapshot_does_not_prove_that_the_robot_stands(self):
        hmi = NavigationHmi()
        hmi.neutral_since = None
        await hmi.refresh()
        hmi.updated -= NEUTRAL_S  # nothing arrived since
        hmi.neutral_since -= NEUTRAL_S
        self.assertFalse(hmi.neutral)
        await hmi.refresh()
        self.assertTrue(hmi.neutral)


if __name__ == "__main__":
    unittest.main()
