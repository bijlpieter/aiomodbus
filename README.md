# Simple asyncio compatible modbus TCP client and server
This library implements the modbus TCP protocol using `asyncio` primitives.
Modbus function codes `1`, `2`, `3`, `4`, `5`, `6`, `15` and `16` are supported.
This covers all the common read and write operations.
Modbus RTU is not (yet) supported.

## Installation
```
pip install aiomb
```
## Usage
`aiomb` exposes the supported modbus function codes as requests and corresponding
responses as classes in `aiomb.functions`:

```
[FC] Request                -> Response
----------------------------------------------------
[ 1] ReadCoils              -> ReadCoilsResponse
[ 2] ReadDiscreteInputs     -> ReadDiscreteInputsResponse
[ 3] ReadHoldingRegisters   -> ReadHoldingRegistersResponse
[ 4] ReadInputRegisters     -> ReadInputRegistersResponse

[ 5] WriteSingleCoil        -> WriteSingleCoilResponse
[ 6] WriteSingleRegister    -> WriteSingleRegisterResponse
[15] WriteMultipleCoils     -> WriteMultipleCoilsResponse
[16] WriteMultipleRegisters -> WriteMultipleRegistersResponse
```

These classes represent the data that is transmitted on the wire.
While you can instantiate these directly, in many cases it might be more practical
to use convenience methods the library exposes. In client code, use the various
`client.read_xxx` and `client.write_xxx` methods, which internally create the request
objects for you, taking into account any preconfigured settings.
In server code, you might use `request.make_response` on any read
requests, and `request.expected_response` on any write requests. These automatically
make the right type of response and validate that the response's values correspond to
the request.

The modbus specification also prescribes a few error codes, which are implemented as
exceptions in `aiomb.exception`:
```
[EC] Exception Class
------------------
[ 1] IllegalFunctionException
[ 2] IllegalDataAddressException
[ 3] IllegalDataValueException
[ 4] ServerDeviceFailureException
[ 5] AcknowledgeException
[ 6] ServerDeviceBusyException
[ 8] MemoryParityException
[10] GatewayPathUnavailableException
[11] GatewayTargetDeviceFailedToRespondException
```

These may be raised when doing a request in the client to signal that the request
returned with an error, or you may raise these in server code to a client that an error
occurred.

### Clients

Instantiate a `AIOModbusClient` to make requests. This client takes care of the
underlying TCP connection and exposes many convenience methods:
```py
import aiomb


async with aiomb.AIOModbusClient(host="...") as client:
    res = await client.read_coils(address=75, quantity=10)
    res = await client.read_discrete_inputs(address=78, quantity=10)
    res = await client.read_holding_registers(address=123, quantity=10)
    res = await client.read_input_registers(address=75, quantity=10)
    res = await client.write_single_coil(address=75, value=True)
    res = await client.write_single_register(address=123, value=42)
    res = await client.write_multiple_coils(address=75, values=[True, False, True])
    res = await client.write_multiple_registers(address=69, values=b"abcdefgh")
```
