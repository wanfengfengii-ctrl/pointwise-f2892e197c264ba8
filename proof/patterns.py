from dataclasses import dataclass

from paper_core import fields, text
from proof.edges import Edge, read_edges


@dataclass(frozen=True)
class Pattern:
    name: str
    left: tuple[Edge, ...]
    right: tuple[Edge, ...]

    def labels(self, side):
        return {edge.label for edge in getattr(self, side)}

    def data(self):
        return {'pattern': self.name, **{
            side: [{'label': e.label, 'mm': e.mm} for e in getattr(self, side)]
            for side in ('left', 'right')
        }}


def read_pattern(data):
    fields(data, ('pattern', 'left', 'right'), ('pairs',))
    return Pattern(text(data['pattern'], '图样名'), read_edges('left', data['left']),
                   read_edges('right', data['right']))
