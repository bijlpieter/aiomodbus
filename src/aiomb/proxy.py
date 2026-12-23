"""A Modbus TCP server that passes requests on to other servers."""

import asyncio
import logging
from collections.abc import Mapping

from aiomb.client import AIOModbusClient
from aiomb.exception import (
    GatewayPathUnavailableException,
    GatewayTargetDeviceFailedToRespondException,
    ModbusException,
    ServerResponseError,
)
from aiomb.functions import ModbusRequest, ModbusResponse
from aiomb.server import AIOModbusServer

logger = logging.getLogger(__name__)

type Target = AIOModbusClient | tuple[AIOModbusClient, int]


class AIOModbusProxy(AIOModbusServer):
    """
    Passes requests on to one or more other servers, and returns their responses.

    Addresses and values are passed on unchanged, so the `uid`, `addressing`,
    `byteorder` and `wordorder` of the clients do not apply. Clients connect when they
    are first needed, and are closed together with the proxy.

    Args:
        target: The client to pass all requests on to, or a client for each unit ID.
            Use `(client, uid)` to pass requests on with another unit ID.
        host: Interface to listen on, use "0.0.0.0" for all IPv4 interfaces.
        port: TCP port to listen on, use 0 to pick a free one (see the `port` property).
        max_concurrent: How many requests each target gets at the same time. Others
            wait for their turn, as many devices only support one.
        handle_timeout: Seconds that a request may take, including waiting for others.
            Should be longer than the `timeout` of the clients.
        total_timeout: Seconds for a whole request, including waiting for it.
        read_timeout: Seconds to wait for a request, so idle clients are disconnected
            after this.
        write_timeout: Seconds that sending the response may take.

    Override `route` or `handle` to change what it does. The methods for each type of
    request, such as `read_coils_request`, are not used.
    """

    _TIMEOUT_EXCEPTION = GatewayTargetDeviceFailedToRespondException

    def __init__(
        self,
        target: AIOModbusClient | Mapping[int, Target],
        host: str = "127.0.0.1",
        port: int = 502,
        max_concurrent: int = 1,
        handle_timeout: float = 15.0,
        total_timeout: float = 30.0,
        read_timeout: float = 10.0,
        write_timeout: float = 10.0,
    ):
        super().__init__(
            host,
            port,
            handle_timeout=handle_timeout,
            total_timeout=total_timeout,
            read_timeout=read_timeout,
            write_timeout=write_timeout,
        )
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be at least 1")
        self.target = target
        self.max_concurrent = max_concurrent
        # One for each client that was used
        self._limits: dict[AIOModbusClient, asyncio.Semaphore] = {}

    async def route(self, request: ModbusRequest, uid: int) -> Target:
        """
        Choose where a request goes: a client, or `(client, uid)` to use another unit
        ID. Override this method for other rules, such as based on `request.range()`.

        Raise a `ModbusException` to refuse the request. Its function code does not
        matter, as it is replaced by that of the request.
        """
        if isinstance(self.target, AIOModbusClient):
            return self.target
        if uid not in self.target:
            raise GatewayPathUnavailableException(
                request.FUNCTION_CODE, f"No target for unit ID {uid}"
            )
        return self.target[uid]

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        """Pass on a request. Override this method to inspect or change responses."""
        fc = request.FUNCTION_CODE
        try:
            target = await self.route(request, uid)
            client, uid = target if isinstance(target, tuple) else (target, uid)
            limit = self._limits.get(client)
            if limit is None:
                limit = self._limits[client] = asyncio.Semaphore(self.max_concurrent)
            async with limit:
                return await client.request(request, uid=uid)
        except ModbusException as e:
            e.function_code = fc | 0x80  # Not always known to `route`
            raise
        except (TimeoutError, asyncio.IncompleteReadError, ServerResponseError) as e:
            logger.warning(
                f"No valid response from target: {str(e) or type(e).__name__}"
            )
            raise GatewayTargetDeviceFailedToRespondException(fc) from e
        except OSError as e:
            logger.warning(f"Could not reach target: {str(e) or type(e).__name__}")
            raise GatewayPathUnavailableException(fc) from e

    async def close(self) -> None:
        """Disconnect all clients, stop listening and disconnect from the targets."""
        try:
            await super().close()
        finally:
            for client in self._limits:
                await client.close()
