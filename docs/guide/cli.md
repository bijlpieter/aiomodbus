# Command line

Installing `aiomb` also adds a small command line tool, to try out a device or to run a server without
writing any code. If your terminal cannot find it, use `python -m aiomb` instead of `aiomb`.

```
aiomb serve
```

This runs a server on port 5020 that stores values in memory, and logs each request. In another terminal:

```
aiomb write 127.0.0.1:5020 100 21.5 --type f32
aiomb read 127.0.0.1:5020 100 --type f32
```

The second command prints `100: 21.5`, the address and the value. Add `--help` to any command to see all its
options.

## Reading

Give the host and the address. The port is 502, unless you add another one to the host:

```
aiomb read 192.168.1.50 0                            # one u16 from a holding register
aiomb read 192.168.1.50 100 --type i32 --gain 10     # a scaled value
aiomb read 192.168.1.50 0 --count 10 --table input   # 10 input registers
aiomb read 192.168.1.50 0 --count 8 --table coil     # 8 coils
aiomb read 192.168.1.50 200 --type str --count 8     # text from 8 registers
aiomb read 192.168.1.50 0 --watch 2                  # repeat every 2 seconds
```

| Option         | Values                                                                       |
| -------------- | ---------------------------------------------------------------------------- |
| `--type`       | A data type such as `u16` (default), `i32` or `f32`, or `str`, `bytes` or `bits` |
| `--count`      | The number of values, or for `str` and `bytes` the number of registers       |
| `--table`      | `holding` (default), `input`, `coil` or `discrete`                           |
| `--gain`       | The stored value is divided by this                                          |
| `--uid`        | The unit ID, 1 by default                                                    |
| `--byteorder`, `--wordorder` | `big` (default) or `little`, see [byte and word order](client.md#byte-and-word-order). Text and bytes only use `--byteorder` |
| `--addressing` | `zero-based` (default), `one-based` or `prefix-convention`, see [addressing](client.md#addressing) |
| `--timeout`    | In seconds, 5 by default                                                     |
| `--verbose`    | Log the bytes that are sent and received, see [logging](client.md#logging)   |
| `--watch`      | Repeat after this many seconds, until you press Ctrl+C                       |

`--type bits` shows the bits of each register, with bit 0 on the right. If you do not know how a device
stores its values, try a few types and word orders until the value makes sense.

`--watch` continues after an error, such as a lost connection. It only stops if the first request is invalid, for
example because the address does not exist.

With `prefix-convention`, the prefix is part of the address. The first input register is 30001, and the first
holding register 40001.

## Writing

Add one or more values after the address. The options are the same, except for `--watch`:

```
aiomb write 192.168.1.50 0 21.5 --gain 10            # stored as 215
aiomb write 192.168.1.50 0 1 2 0xff                  # 3 registers
aiomb write 192.168.1.50 0 on off --table coil       # 2 coils
aiomb write 192.168.1.50 200 "Boiler 1" --type str --count 8
aiomb write 192.168.1.50 210 "01 23 45 67" --type bytes
```

- For text, `--count` fills up the remaining registers with null characters. Without it, only the registers of
  the new text are written, so the end of a longer old text would remain.
- Registers are written with function code 16, and coils with 15. If your device does not support those, add
  `--single` to use 6 and 5. Each value is then sent in a request of its own, and only 16-bit types are possible.

Values that do not fit their type are refused, but the tool does not know the limits of your device. Check its
manual before you write to it.

## Serving

```
aiomb serve --host 0.0.0.0 --port 5020
```

The server is an [`AIOModbusDummy`](server.md#testing-without-a-device): coils and holding registers start
empty and are lost when it stops, input registers contain their own address, and discrete inputs are on for
odd addresses. By default only programs on the same computer can connect, `--host 0.0.0.0` also allows others.

## Proxy

```
aiomb proxy 192.168.1.50 --host 0.0.0.0 --port 5020
```

This passes all requests on to a device and logs them, together with the response or error. Use it to see what
another program does with a device, or to share a device that only accepts one connection. It has the options of
`serve`, the `--timeout` of the device, and `--max-concurrent`. The guide on the [proxy](proxy.md) explains these,
and how to write your own with several devices or other rules.

!!! warning

    With `--host 0.0.0.0`, anyone on your network can control the device through the proxy.

## Log

`serve` and `proxy` show a line for each request, with the unit ID, the function code, the addresses and the
values:

```
16:21:01.575  Client 127.0.0.1:49504 connected
16:21:01.611  Unit 1    write holding (16)  100-101      16812 0
16:21:01.782  Unit 1    read input (4)      0-3          0 1 2 3
16:21:01.954  Unit 1    write coil (15)     3-5          1 0 1
16:21:04.430  Unit 1    read holding (3)    0            error 10: gateway path unavailable
16:21:04.430  Client 127.0.0.1:49504 disconnected
```

- Registers are shown as `u16`, since a request does not say which data type they contain. The first line that
  writes, for example, is the `f32` 21.5.
- Addresses are zero-based, as they are sent.
- At most 16 values are shown, add `--verbose` to see all of them.
- In a terminal, writes are yellow and errors are red. Set the environment variable `NO_COLOR=1` to turn colors off.

The log goes to the standard error output, so you can save it with `aiomb serve 2> log.txt`.

## In scripts

Values are printed to the standard output, and errors to the standard error output. The exit code is 0 if the
command succeeded, 1 if it failed, and 2 if the options are not valid.
