"""Read-only circuit explanations, independent of the LCEDA writer. No SPICE claims."""

from collections import defaultdict
from fractions import Fraction
from itertools import combinations

from .circuit import Circuit, pin


def _solve(matrix):
    # Positive resistor conductances and an anchored DC graph give a nonsingular
    # reduced Laplacian. Work with exact rationals for these small networks.
    for i, row in enumerate(matrix):
        pivot = row[i]
        if not pivot:
            raise ValueError("直流工作点不唯一。")
        matrix[i] = [v / pivot for v in row]
        for j, other in enumerate(matrix):
            if j != i and other[i]:
                matrix[j] = [
                    v - other[i] * w for v, w in zip(other, matrix[i], strict=True)
                ]
    return [r[-1] for r in matrix]


def voltage(graph, inputs, high=None, closed=None):
    """Ideal DC levels after merging all closed contacts on a validated graph."""
    aliases = {}

    def alias(n):
        while n in aliases:
            n = aliases[n]
        return n

    contacts = [closed] if isinstance(closed, dict) else closed or []
    for sw in contacts:
        a, b = alias(sw["a"]), alias(sw["b"])
        if a != b:
            aliases[b] = a

    known = {
        alias(k): Fraction(v)
        for k, v in [
            ("GND", 0),
            ("V33", 3300),
            *((k, 3300 if k == high else 0) for k in inputs),
        ]
    }
    edges = [
        (alias(c["a"]), alias(c["b"]), 10 if c["kind"] == "R1K" else 1)
        for c in graph["components"]
        if c["kind"] in ("R1K", "R10K")
    ]
    nodes = sorted({n for a, b, _ in edges for n in (a, b)} - known.keys())
    m = [[Fraction(0)] * (len(nodes) + 1) for _ in nodes]
    for a, b, g in edges:
        for left, right in ((a, b), (b, a)):
            if left in known:
                continue
            i = nodes.index(left)
            m[i][i] += g
            if right in known:
                m[i][-1] += g * known[right]
            else:
                m[i][nodes.index(right)] -= g
    known.update(zip(nodes, _solve(m), strict=True))
    return {
        n: float(known[alias(n)]) / 1000
        for n in {
            pin(t)[1]
            for h in graph["headers"]
            for t in h["pins"]
            if t.startswith("OUT:")
        }
    }


def explain(spec):
    graph = Circuit.parse(spec).graph
    endpoints = defaultdict(list)
    inputs = []
    outputs = []
    switches = []
    labels = defaultdict(int)
    for i, h in enumerate(graph["headers"], 1):
        for j, token in enumerate(h["pins"], 1):
            role, n = pin(token)
            endpoints[n].append(f"J{i}.{j}")
            if role == "IN":
                inputs.append(n)
            if role == "OUT" and n not in outputs:
                outputs.append(n)
    for c in graph["components"]:
        sw = c["kind"] == "SW"
        stem = "SW" if sw else c["kind"][0]
        labels[stem] += 1
        ref = stem + str(labels[stem])
        if sw:
            switches.append((ref, c))
        endpoints[c["a"]].append(ref + (".A" if sw else ".1"))
        endpoints[c["b"]].append(ref + (".B" if sw else ".2"))
    cases = (
        [("初始", None, None)]
        + [(f"{s} = 3.3 V", s, None) for s in inputs]
        + [(f"按下 {ref}", None, c) for ref, c in switches]
        + [(f"{s} = 3.3 V，按下 {ref}", s, c) for s in inputs for ref, c in switches]
    )
    rows = []
    for label, hi, sw in cases:
        levels = voltage(graph, inputs, hi, sw)
        rows.append([label, *[round(levels[n], 4) for n in outputs]])
    result = {"nets": dict(endpoints), "outputs": outputs, "points": rows}
    # Only alece.circuit/1 enters this exhaustive calculation. Its validated
    # one-page placement bounds the number of contacts before enumeration.
    if not inputs and len(switches) >= 2:
        chords = []
        for size in range(2, len(switches) + 1):
            for group in combinations(switches, size):
                levels = voltage(graph, [], closed=[sw for _, sw in group])
                label = "同时按下 " + " + ".join(ref for ref, _ in group)
                chords.append([label, *[round(levels[n], 4) for n in outputs]])
        result["chords"] = chords
    return result
