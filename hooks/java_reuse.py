"""Suggest existing Ixdar APIs from Java operations, even inside larger methods.

Run python hooks/java_reuse.py CHECKOUT for the pending change, FILE for one file
or a directory under src/main/java to audit a package. Diff and file scans include
directly referenced sibling types. These suggestions never reject a change.
"""

import argparse
import bisect
import re
from pathlib import Path

from method_index import changed_sources, describe, load_index, module_root, signature, tokenize

API_DIRS = {
    "UnionFind": "ixdar/numeric/graph",
    "Dijkstra": "ixdar/numeric/graph",
    "EdgeKey": "ixdar/geometry/mesh/data/representation",
    "PackedPoints": "ixdar/geometry/mesh/data/representation",
}

# Java tokens separated by one space. Backreferences require the same operands
# throughout a calculation. Bounded gaps stay inside the local computation.
RULES = {
    "UnionFind.find": (
        "path compression in a parent array",
        r"while \( (?P<p>\w+) \[ (?P<i>\w+) \] ! = (?P=i) \) \{ "
        r"(?P=p) \[ (?P=i) \] = (?P=p) \[ (?P=p) \[ (?P=i) \] \]",
    ),
    "EdgeKey.undirected": (
        "smaller vertex in the high 32 bits and larger vertex in the low bits",
        r"\( long \) Math \. min \( (?P<a>\w+) , (?P<b>\w+) \) < < (?:Integer \. SIZE|32) "
        r"(?:\) )?\| (?:\( )?Math \. max \( (?:(?P=a) , (?P=b)|(?P=b) , (?P=a)) \)",
    ),
    "Dijkstra.edgeLengths": (
        "edge lengths stored by edge ID",
        r"(?P<edge>\w+) = (?P<mesh>\w+) \. edgeIdAt \( \w+ \) ; "
        r"\w+ \[ (?P=edge) \] = (?P=mesh) \. edgeLength \( (?P=edge) \) ;",
    ),
    "PackedPoints.centroid": (
        "sum of packed points divided by the point count, check accumulation precision",
        r"(?P<center>\w+) = new Vector3f \( \) ; for \( int (?P<i>\w+) = 0 ; (?P=i) < "
        r"(?P<n>\w+(?: \. size \( \))?) ; (?P=i) \+ \+ \) (?:\{ )?"
        r"(?P=center) \. add \( (?P<points>\w+) \. at \( (?P=i) \) \) ; "
        r"(?:\} )?[^{}]{0,180}?(?P=center) \. div \( (?P=n) \)",
    ),
    "PackedPoints.nearest": (
        "minimum squared distance and its index, check storage layout and candidate filters",
        r"for \( int (?P<i>\w+) = \w+ ; [^{};]{1,110} ; (?P=i) \+ \+ \) \{ "
        r"(?:double|float) (?P<d>\w+) = [^;{}]{0,70}\. distanceSquared \( [^;{}]{1,90} \) ; "
        r"if \( (?P=d) < (?P<best>\w+) \) \{ "
        r"(?:\w+ = (?P=i) ; (?P=best) = (?P=d)|(?P=best) = (?P=d) ; \w+ = (?P=i)) ;",
    ),
}
PATTERNS = {name: re.compile(pattern) for name, (_, pattern) in RULES.items()}


def operations(tokens):
    """Yield one source offset per distinct operation in a file, ignoring comments and literals."""
    words = []
    offsets = []
    position = 0
    for kind, word, offset in tokens:
        if kind in ("string", "text", "char"):
            word = "#"
        offsets.append(position)
        words.append(word)
        position += len(word) + 1
    text = " ".join(words)
    for name, pattern in PATTERNS.items():
        match = pattern.search(text)
        if match:
            yield name, tokens[bisect.bisect_right(offsets, match.start()) - 1][2]


def calculations(index, relative, root, files):
    """Find matching public static calculations in other files of this module."""
    for method in index.files.get(relative, {}).get("methods", []):
        expression = method["calculation"]
        if not expression or method["annotated"]:
            continue
        for other, candidate in sorted(index.by_signature[signature(method)], key=lambda record: record[0]):
            if relative == other or not candidate["public"] or candidate["calculation"] != expression:
                continue
            if method["public"] and relative < other and Path(root, other) in files:
                continue
            yield method["line"], f"same calculation as {describe((other, candidate))}"
            break


def suggestions(paths, siblings=True, indexes=None):
    """Inspect each input and at most one hop of package-local references."""
    files = {Path(path).resolve(): None for path in paths}
    if indexes is None:
        indexes = {}
    queue = list(files)
    for path in queue:
        if path.suffix != ".java" or not path.is_file():
            continue
        root = module_root(str(path))
        if not root:
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        tokens = tokenize(source)
        if siblings and not files[path]:
            # Collect references once per type, even when a hot loop mentions it repeatedly.
            names = {word for kind, word, _ in tokens if kind == "ident" and word[0].isupper()}
            for word in sorted(names):
                neighbor = path.with_name(word + ".java")
                if neighbor not in files and neighbor.is_file():
                    files[neighbor] = path.name
                    queue.append(neighbor)
        if root not in indexes:
            indexes[root] = load_index(root)
        index = indexes[root]
        relative = str(path.relative_to(root))
        via = f" (referenced by {files[path]})" if files[path] else ""
        for line, message in calculations(index, relative, root, files):
            yield f"{path.name}:{line}{via}: {message}. [ReuseSuggestion]"
        for name, offset in operations(tokens):
            owner, method = name.split(".")
            target = str(Path(API_DIRS[owner]) / (owner + ".java"))
            if relative == target:
                continue
            candidates = index.files.get(target, {}).get("methods", [])
            if any(m["name"] == method and m["public"] for m in candidates):
                line = source.count("\n", 0, offset) + 1
                yield f"{path.name}:{line}{via}: {RULES[name][0]}. Consider {name}(). [ReuseSuggestion]"


def audit(path):
    """Select a file, a full production package or a checkout's pending Java edits."""
    path = Path(path).resolve()
    if path.is_file():
        return suggestions([path])
    if module_root(str(path / "Source.java")):
        return suggestions(sorted(path.rglob("*.java")), siblings=False)
    return suggestions(sorted(changed_sources(str(path))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="checkout, Java file or production package")
    path = parser.parse_args().path
    if not path.exists():
        parser.error(f"no such path: {path}")
    for report in audit(path):
        print(report)
