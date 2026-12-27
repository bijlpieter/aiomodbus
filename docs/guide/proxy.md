# Proxy

`AIOModbusProxy` is a [server](server.md) that passes requests on to another server, and returns its
responses. You can use it to:

- let several programs use a device that only accepts one connection;
- reach devices on a separate network through one computer;
- offer several devices at one address, each with its own unit ID;
- log requests, or only allow some of them.

```py
import asyncio

from aiomb import AIOModbusClient, AIOModbusProxy


async def main():
    device = AIOModbusClient(host="192.168.1.50")
    await AIOModbusProxy(device, host="0.0.0.0", port=5020).serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
```

Addresses, values and unit IDs are passed on unchanged. Of the options of the client, only the `host`, `port`,
`timeout`, `idle_timeout` and `max_concurrent` matter here. It connects when the first request arrives, so the proxy also starts if the
device is offline, and it is closed together with the proxy.

!!! warning

    Modbus has no authentication. Anyone who can reach the proxy can read from and write to the devices
    behind it, also if those are on a network that they cannot reach themselves.

## Several devices

Pass a client for each unit ID. Requests for other unit IDs are refused:

```py
boiler = AIOModbusClient(host="192.168.1.50")
meter = AIOModbusClient(host="192.168.1.51")

proxy = AIOModbusProxy({1: boiler, 2: (meter, 1)}, port=5020)
```

Requests for unit 1 go to the boiler. Those for unit 2 go to the meter, which itself has unit ID 1.

## Custom rules

Override `route` for any other rule. It returns a client, or `(client, uid)` to change the unit ID. Raise
a [Modbus exception](errors.md) to refuse the request. For example, this proxy is read-only, and gets
addresses from 1000 from another device:

```py
from aiomb.exception import IllegalDataAddressException, IllegalFunctionException
from aiomb.functions import ModbusRequest, WriteRequest


class HouseProxy(AIOModbusProxy):
    def __init__(self, boiler: AIOModbusClient, meter: AIOModbusClient, **kwargs):
        super().__init__(boiler, **kwargs)
        self.meter = meter

    async def route(self, request: ModbusRequest, uid: int):
        if isinstance(request, WriteRequest):
            raise IllegalFunctionException(request.FUNCTION_CODE)

        addresses = request.range()
        if addresses[0] >= 1000:
            return self.meter
        if addresses[-1] >= 1000:  # Partly for both devices
            raise IllegalDataAddressException(request.FUNCTION_CODE)
        return await super().route(request, uid)
```

- `WriteRequest` includes all function codes that write, also those that a later version of `aiomb` adds. Checking for
  specific requests instead, such as `WriteSingleRegister`, would let the others through.
- A request goes to one device as a whole, so decide what to do with those that cover addresses of two.
- Coils, discrete inputs, holding registers and input registers all have their own addresses. Check the type
  of the request if you want to tell them apart.
- The address itself cannot be changed, so the meter should have its values at 1000 and up as well.

To log or change responses, override `handle` and call `super().handle(request, uid)`.

## Several requests at once

All programs share one connection to the device. As many devices handle only one request at a time, the proxy
sends the next one after the previous response. If your device can handle more, increase the
[`max_concurrent`](client.md#concurrent-requests) of its client, which can be much faster:

```py
device = AIOModbusClient(host="192.168.1.50", max_concurrent=4)
```

This also means that requests wait for each other. If one unit behind a gateway is offline, every request for
it delays the others until the `timeout` of the client. Set that as low as your devices allow, such as
`AIOModbusClient(host="192.168.1.50", timeout=2)`.

## Errors

Errors of the device are passed on unchanged. The proxy itself adds these:

| Exception                                     | Raised when                                                  |
| --------------------------------------------- | ------------------------------------------------------------ |
| `GatewayPathUnavailableException`             | Connecting to the device failed, or the unit ID has no client |
| `GatewayTargetDeviceFailedToRespondException` | The device did not respond in time, or the response was invalid |
| `IllegalFunctionException`                    | The [function code](../reference/requests.md) is not supported by `aiomb` |

Failed requests are not repeated, as the device may have handled a write before the connection was lost.
Whoever sent the request can decide to try again.

The options are the timeouts of [`AIOModbusServer`](server.md), with a `handle_timeout` of 15 seconds and a
`total_timeout` of 30 seconds. The `handle_timeout` includes waiting for other requests. Keep it longer than
the `timeout` of your clients, so that they notice when a connection is dead. Programs often give up sooner than that, so make sure that their
timeout is longer than that of the proxy if you want them to receive these errors.
