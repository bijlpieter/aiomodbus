"""A Modbus TCP server that passes requests on to other servers."""

import asyncio
import logging
from collections.abc import Mapping

from aiomb.client import AIOModbusClient
from aiomb.exception import (
    GatewayPathUnavailableException,
    GatewayTargetDeviceFailedToRespondException,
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
    are first needed, and are closed together with the proxy. The `max_concurrent` of
    each client is how many requests its server gets at the same time, others wait for
    their turn.

    Args:
        target: The client to pass all requests on to, or a client for each unit ID.
            Use `(client, uid)` to pass requests on with another unit ID.
        host: Interface to listen on, use "0.0.0.0" for all IPv4 interfaces.
        port: TCP port to listen on, use 0 to pick a free one (see the `port` property).
        total_timeout: Seconds for a whole request, including waiting for it.
        read_timeout: Seconds to wait for a request, so idle clients are disconnected
            after this.
        handle_timeout: Seconds that a request may take, including waiting for others.
            Should be longer than the `timeout` of the clients.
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
        *,
        total_timeout: float = 30.0,
        read_timeout: float = 10.0,
        handle_timeout: float = 15.0,
        write_timeout: float = 10.0,
    ):
        super().__init__(
            host,
            port,
            total_timeout=total_timeout,
            read_timeout=read_timeout,
            handle_timeout=handle_timeout,
            write_timeout=write_timeout,
        )
        self.target = target
        self._used: set[AIOModbusClient] = set()  # These are closed with the proxy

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
                message=f"No target for unit ID {uid}"
            )
        return self.target[uid]

    async def handle(self, request: ModbusRequest, uid: int) -> ModbusResponse:
        """Pass on a request. Override this method to inspect or change responses."""
        try:
            target = await self.route(request, uid)
            client, uid = target if isinstance(target, tuple) else (target, uid)
            self._used.add(client)
            return await client.request(request, uid=uid)
        except (TimeoutError, asyncio.IncompleteReadError, ServerResponseError) as e:
            logger.warning(
                f"No valid response from target: {str(e) or type(e).__name__}"
            )
            raise GatewayTargetDeviceFailedToRespondException() from e
        except OSError as e:
            logger.warning(f"Could not reach target: {str(e) or type(e).__name__}")
            raise GatewayPathUnavailableException() from e

    async def close(self) -> None:
        """Disconnect all clients, stop listening and disconnect from the targets."""
        try:
            await super().close()
        finally:
            for client in self._used:
                await client.close()
