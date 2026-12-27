# Errors

```py
from aiomb.exception import IllegalDataAddressException, ModbusException

try:
    response = await client.read_holding_registers(address=9000)
except IllegalDataAddressException:
    print("The device has no such register")
except ModbusException as exc:
    print(f"The device returned an error: {exc}")
```

| Exception                     | Raised when                                                    |
| ----------------------------- | -------------------------------------------------------------- |
| A `ModbusException` subclass  | The server returned an error, or the request itself is invalid |
| `ServerResponseError`         | The response is malformed or does not match the request        |
| `ValueError`, `struct.error`, `OverflowError` | A value does not fit its type or limits        |
| `TimeoutError`                | The request took longer than `timeout`                         |
| `OSError`                     | Connecting failed or the connection was lost                   |
| `asyncio.IncompleteReadError` | The server closed the connection during a request              |

To see what the device sent, turn on the [log of the client](client.md#logging).

Requests are validated before they are sent, so an invalid address or quantity raises a
`ModbusException` subclass without contacting the server.

The codes are available as `exc.fc()` and `exc.exception_code`. An error code that is not
listed below is raised as a plain `ModbusException`. These are its subclasses in
`aiomb.exception`:

| Code | Exception                                     |
| ---- | --------------------------------------------- |
| 1    | `IllegalFunctionException`                    |
| 2    | `IllegalDataAddressException`                 |
| 3    | `IllegalDataValueException`                   |
| 4    | `ServerDeviceFailureException`                |
| 5    | `AcknowledgeException`                        |
| 6    | `ServerDeviceBusyException`                   |
| 8    | `MemoryParityException`                       |
| 10   | `GatewayPathUnavailableException`             |
| 11   | `GatewayTargetDeviceFailedToRespondException` |
