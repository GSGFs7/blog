"""RFC 8949
Concise Binary Object Representation (binary JSON)
"""

import struct
from enum import IntEnum
from typing import Any


class CBORDecodeError(ValueError):
    pass


class MajorType(IntEnum):
    UNSIGNED_INT = 0
    NEGATIVE_INT = 1
    BYTE_STRING = 2
    TEXT_STRING = 3
    ARRAY = 4
    MAP = 5
    TAG = 6
    SIMPLE_OR_FLOAT = 7


_INT_STRUCTS: dict[int, struct.Struct] = {
    24: struct.Struct(">B"),
    25: struct.Struct(">H"),
    26: struct.Struct(">I"),
    27: struct.Struct(">Q"),
}

_SIMPLE_VALUES: dict[int, Any] = {
    20: False,
    21: True,
    22: None,
    23: None,
}

_FLOAT_STRUCTS: dict[int, struct.Struct] = {
    25: struct.Struct(">e"),
    26: struct.Struct(">f"),
    27: struct.Struct(">d"),
}


class CBORDecoder:
    MAX_DEPTH = 16
    MAX_COLLECTION_ITEMS = 1024
    MAX_BYTES_LENGTH = 65536

    def __init__(self, data: bytes, offset: int = 0) -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise CBORDecodeError("CBOR input must be bytes.")
        self._data = bytes(data)

        if not (0 <= offset <= len(self._data)):
            raise CBORDecodeError("Invalid CBOR offset.")
        self.offset = offset

    def decode(self) -> Any:
        value = self.decode_next()
        if self.offset != len(self._data):
            raise CBORDecodeError("Unexpected trailing bytes after CBOR item.")
        return value

    def decode_next(self) -> Any:
        return self._read_item(0)

    def _read_item(self, depth: int) -> Any:
        if depth > self.MAX_DEPTH:
            raise CBORDecodeError("CBOR nesting depth exceeded.")

        initial = self._read_exact(1, "Unexpected end of CBOR input.")[0]
        major_type = MajorType(initial >> 5)  # high 3 bit
        additional = initial & 0x1F  # low 5 bit
        if major_type is MajorType.SIMPLE_OR_FLOAT:
            return self._read_simple_or_float(additional)

        argument = self._read_argument(additional)
        match major_type:
            case MajorType.UNSIGNED_INT:
                return argument
            case MajorType.NEGATIVE_INT:
                return -1 - argument
            case MajorType.BYTE_STRING:
                return self._read_bytes(argument)
            case MajorType.TEXT_STRING:
                return self._read_text(argument)
            case MajorType.ARRAY:
                return self._read_array(argument, depth + 1)
            case MajorType.MAP:
                return self._read_map(argument, depth + 1)
            case MajorType.TAG:
                return self._read_item(depth + 1)

    def _read_argument(self, additional: int) -> int:
        if additional < 24:
            return additional
        if (packer := _INT_STRUCTS.get(additional)) is not None:
            return self._unpack(packer, "Unexpected end of CBOR integer.")
        raise CBORDecodeError("Unsupported or indefinite-length CBOR argument.")

    def _read_bytes(self, length: int, *, label: str = "byte") -> bytes:
        error_message = f"Invalid CBOR {label} string length."
        if length > self.MAX_BYTES_LENGTH:
            raise CBORDecodeError(error_message)
        return self._read_exact(length, error_message)

    def _read_text(self, length: int) -> str:
        chunk = self._read_bytes(length, label="text")
        try:
            return chunk.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CBORDecodeError("Invalid UTF-8 in CBOR text string.") from exc

    def _read_array(self, length: int, depth: int) -> list[Any]:
        if length > self.MAX_COLLECTION_ITEMS:
            raise CBORDecodeError("CBOR array exceeds item limit.")
        return [self._read_item(depth) for _ in range(length)]

    def _read_map(self, length: int, depth: int) -> dict[Any, Any]:
        if length > self.MAX_COLLECTION_ITEMS:
            raise CBORDecodeError("CBOR map exceeds item limit.")
        mapping: dict[Any, Any] = {}
        for _ in range(length):
            key = self._read_item(depth)
            if isinstance(key, bool) or not isinstance(key, (int, str, bytes)):
                raise CBORDecodeError("Unsupported CBOR map key type.")
            if key in mapping:
                raise CBORDecodeError("Duplicate key in CBOR map.")
            mapping[key] = self._read_item(depth)
        return mapping

    def _read_simple_or_float(self, additional: int) -> Any:
        if additional in _SIMPLE_VALUES:
            return _SIMPLE_VALUES[additional]
        if (packer := _FLOAT_STRUCTS.get(additional)) is not None:
            return self._unpack(packer, "Unexpected end of CBOR float.")
        raise CBORDecodeError("Unsupported CBOR simple value.")

    def _read_exact(self, size: int, error_message: str) -> bytes:
        end = self.offset + size
        if end > len(self._data):
            raise CBORDecodeError(error_message)
        chunk = self._data[self.offset : end]
        self.offset = end
        return chunk

    def _unpack(self, packer: struct.Struct, error_message: str) -> Any:
        return packer.unpack(self._read_exact(packer.size, error_message))[0]
