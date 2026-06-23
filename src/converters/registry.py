"""Central registry for all DataConverter subclasses."""

from __future__ import annotations
from pathlib import Path
from typing import Optional, Type

from .base import DataConverter


class ConverterRegistry:
    """
    Maintains the list of registered converters and routes user selections.

    Usage
    -----
    ConverterRegistry.register(MyConverter)
    converter_cls = ConverterRegistry.get("My Converter Name")
    all_names = ConverterRegistry.names()
    """

    _converters: dict[str, Type[DataConverter]] = {}

    @classmethod
    def register(cls, converter_cls: Type[DataConverter]) -> None:
        cls._converters[converter_cls.name] = converter_cls

    @classmethod
    def get(cls, name: str) -> Optional[Type[DataConverter]]:
        return cls._converters.get(name)

    @classmethod
    def names(cls) -> list[str]:
        return list(cls._converters.keys())

    @classmethod
    def all(cls) -> list[Type[DataConverter]]:
        return list(cls._converters.values())
