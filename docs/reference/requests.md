# Requests and responses

Each function code has a request and a response class in `aiomb.functions`. See [level 1](../levels.md#level-1-requests-and-responses) for how to use them.

| Code | Request                  | Response                         |
| ---- | ------------------------ | -------------------------------- |
| 1    | `ReadCoils`              | `ReadCoilsResponse`              |
| 2    | `ReadDiscreteInputs`     | `ReadDiscreteInputsResponse`     |
| 3    | `ReadHoldingRegisters`   | `ReadHoldingRegistersResponse`   |
| 4    | `ReadInputRegisters`     | `ReadInputRegistersResponse`     |
| 5    | `WriteSingleCoil`        | `WriteSingleCoilResponse`        |
| 6    | `WriteSingleRegister`    | `WriteSingleRegisterResponse`    |
| 15   | `WriteMultipleCoils`     | `WriteMultipleCoilsResponse`     |
| 16   | `WriteMultipleRegisters` | `WriteMultipleRegistersResponse` |

## Requests

All requests have the methods of `ModbusRequest`.

::: aiomb.functions.ModbusRequest
    options:
      heading_level: 3

::: aiomb.functions.ReadCoils
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadDiscreteInputs
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadHoldingRegisters
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadInputRegisters
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteSingleCoil
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteSingleRegister
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteMultipleCoils
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteMultipleRegisters
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

## Responses

All responses have the methods of `ModbusResponse`.

::: aiomb.functions.ModbusResponse
    options:
      heading_level: 3

::: aiomb.functions.ReadCoilsResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadDiscreteInputsResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadHoldingRegistersResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.ReadInputRegistersResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteSingleCoilResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteSingleRegisterResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteMultipleCoilsResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

::: aiomb.functions.WriteMultipleRegistersResponse
    options:
      heading_level: 3
      inherited_members: true
      filters: ["!^_", "!^(parse_request|fc|dummy_response|decode_request|decode_response)$"]

## Header

::: aiomb.mbap.MBAPHeader
    options:
      heading_level: 3
