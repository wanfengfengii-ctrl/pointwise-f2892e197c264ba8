from dataclasses import dataclass

from paper_core import fields, number, require, text


@dataclass(frozen=True)
class Edge:
    side: str
    label: str
    mm: int


def read_edges(side, rows):
    require(side in ('left', 'right'), 400, 'invalid_edge', '裁口侧别错误')
    require(isinstance(rows, list) and rows, 400, 'invalid_edge', '每侧至少需要一个裁口')
    edges = {}
    for row in rows:
        fields(row, ('label', 'mm'))
        label = text(row['label'], '裁口标签')
        require(label not in edges, 400, 'duplicate_edge', '同侧裁口标签重复')
        edges[label] = Edge(side, label, number(row['mm'], '整数毫米'))
    return tuple(edges[label] for label in sorted(edges))
