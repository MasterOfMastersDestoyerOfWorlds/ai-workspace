"""Exercise the incremental Java rules with the same Checkstyle classpath as the edit hook."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import checkstyle_edit as checks


class NestedClassTest(unittest.TestCase):
    def test_only_new_named_nested_classes_and_records_are_reported(self):
        source = """interface MeshTopology {
    final class TriangleView {}
    record Pair(int first, int second) {}
}
class Outer {
    static class Existing {}
    @Deprecated
    static final class Packed {}
    Class<?> type = Outer.class;
    String text = "class Example {}";
    /* class Example {} */
    Object anonymous = new Object() {};
    void run() {
        class Local {}
    }
}
record TopLevel(int value) {}
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Outer.java"
            path.write_text(source, encoding="utf-8")
            config = str(Path(directory) / "incremental.xml")
            pom = checks.repo_path("Ixdar") / "pom.xml"
            classpath = checks.resolve_classpath(pom.read_text(encoding="utf-8"))
            cases = [
                (set(range(1, 18)) - {6}, [2, 3, 8, 14]),
                (None, [2, 3, 6, 8, 14]),
            ]
            for added, expected in cases:
                with (
                    self.subTest(added=added),
                    patch.object(checks, "INCREMENTAL_CONFIGURATION", config),
                    patch.object(checks, "added_lines", return_value=added),
                ):
                    reports = checks.new_method_violations(classpath, str(path))
                    lines = [int(line.split(":")[1]) for line in reports if "[NestedClass]" in line]
                    self.assertEqual(lines, expected, reports)
