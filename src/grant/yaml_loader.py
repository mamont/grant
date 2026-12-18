"""Shared safe YAML reader for records and Markdown front matter."""

from collections.abc import Hashable
from typing import cast, override

import yaml


class UniqueLoader(yaml.SafeLoader):
    """Reject duplicate YAML fields before the last value can hide earlier work."""

    @override
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, object]:
        mapping = super().construct_mapping(node, deep=deep)
        pairs = cast(list[tuple[yaml.Node, yaml.Node]], node.value)
        if len(mapping) != len(pairs):
            raise yaml.YAMLError(f"duplicate key in mapping at {node.start_mark}")
        return mapping
