# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""The ROS 2 Humble launcher can use Python 3.10. Omni Agent still runs in its own 3.11+ environment."""

import sys

if sys.version_info >= (3, 11):
    import tomllib
    from asyncio import timeout
else:
    import tomli as tomllib
    from async_timeout import timeout

__all__ = ["timeout", "tomllib"]
