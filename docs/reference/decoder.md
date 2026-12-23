# Decoder

Converts the registers of a response, available as `response.decode`. See [reading](../guide/client.md#reading) for examples.

It has a method for each data type:

| Type             | Single value                           | Tuple of values                            |
| ---------------- | -------------------------------------- | ------------------------------------------ |
| Signed integer   | `to_i8` `to_i16` `to_i32` `to_i64`     | `to_i8s` `to_i16s` `to_i32s` `to_i64s`     |
| Unsigned integer | `to_u8` `to_u16` `to_u32` `to_u64`     | `to_u8s` `to_u16s` `to_u32s` `to_u64s`     |
| Float            | `to_f16` `to_f32` `to_f64`             | `to_f16s` `to_f32s` `to_f64s`              |
| Complex          | `to_c64` `to_c128`                     | `to_c64s` `to_c128s`                       |
| Other            | `to_bytes` `to_str`                    | `to_bits` (a list)                         |

::: aiomb.util.Decoder
    options:
      filters: ["!^_", "!^to_[iufc][0-9]"]
