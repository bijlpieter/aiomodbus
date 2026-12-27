# Changelog

Versions follow [semantic versioning](https://semver.org): from 1.0.0 on, only a new major version can break
existing code.

## 1.1.0 (2026-12-27)

- **Change some bits of a register** in one step, with `write_register_bits` or `mask_write_register` (function code 22).
- The memory of a server has `read_register_bits` and `write_register_bits` too.
- **The client logs** what it sends and receives to `aiomb.client`, at the `DEBUG` level. `aiomb read` and `aiomb write`
  show it with `--verbose`.
- **Servers** support function code 22 as well. It uses your existing methods, override `mask_write_register_request` to
  change that.
- **Proxies** now pass on function code 22, which they refused before. Check your own rules: those that refuse every
  `WriteRequest` include it, those that check for specific requests do not.
- The memory and specification servers handle writes of registers one at a time, so clients wait for each other if
  `on_write_registers` or `on_write` takes long. Do not write to the server itself through a client in these methods, as
  that now fails after the `handle_timeout`. Change its `holding` or `values` instead.

## 1.0.0 (2026-12-23)

The first stable release. The 0.x versions were prototypes with a different API, so their changes are not listed.

- **Client** with methods for each data type, such as `read_f32` and `write_u16s`, and for function codes 1 to 6, 15
  and 16. Requests can run concurrently, up to `max_concurrent` at the same time, and the connection is opened
  again when needed.
- **Values of different types** in one request, with `read_struct` and `write_struct`.
- **Specifications** that describe a device as a class, including nested and repeated data, limits, enums and
  missing values.
- **Byte order, word order and address numbering** can be set for a client, and the orders also for a device or a
  single value.
- **Servers** that keep registers in memory, share a specification, or answer each request with your own code.
- **Proxy** to pass requests on to one or more devices.
- **Command line tool** to read, write, serve and proxy without writing code.
- Python 3.12 and newer, without dependencies, and fully type hinted.
