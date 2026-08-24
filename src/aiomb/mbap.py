import struct
from typing import Literal, Self

from aiomb.exception import ServerResponseError


class MBAPHeader:
    MBAP = ">HHHB"
    MBAP_HEADER_SIZE = struct.calcsize(MBAP)

    def __init__(
        self,
        transaction_id: int,
        protocol_id: Literal[0],
        length: int,
        unit_id: int,
    ):
        self.transaction_id = transaction_id
        self.protocol_id = protocol_id
        self.length = length
        self.unit_id = unit_id

    @classmethod
    def from_bytes(cls, header: bytes) -> Self:
        transaction_id, protocol_id, length, unit_id = struct.unpack(cls.MBAP, header)
        if protocol_id != 0:
            raise ServerResponseError(
                f"Received invalid protocol ID: {protocol_id} (should be 0)"
            )
        return cls(
            transaction_id=transaction_id,
            protocol_id=protocol_id,
            length=length,
            unit_id=unit_id,
        )

    def to_bytes(self) -> bytes:
        return struct.pack(
            self.MBAP,
            self.transaction_id,
            self.protocol_id,
            self.length,
            self.unit_id,
        )
