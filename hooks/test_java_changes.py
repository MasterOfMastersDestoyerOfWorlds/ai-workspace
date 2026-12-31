"""Regression tests for the shared Java edit and ticket comparison."""

import unittest
from unittest.mock import patch

import checkstyle_edit
from method_index import java_additions


class JavaChangesTest(unittest.TestCase):
    def test_untracked_move_and_mixed_edits(self):
        diff = """diff --git Caller.java Caller.java
--- Caller.java
+++ Caller.java
@@ -4,3 +4,4 @@
-    private GL paint(GL value) {
-        return GL.create(1);
-    String label = "GL";
+    private Gl paint(Gl value) {
+        return Gl.create(2);
+    String label = "Gl";
+    private Gl newHelper() {
diff --git GL.java Gl.java
similarity index 91%
rename from GL.java
rename to Gl.java
--- GL.java
+++ Gl.java
@@ -1,2 +1,2 @@
-public class GL {
-    private static class VAOExtension {
+public class Gl {
+    private static class VaoExtension {
@@ -9 +9 @@
-    private VAOExtension vao;
+    private VaoExtension vao;
@@ -22,0 +23 @@
+    private void added() {}
"""
        changes = java_additions("/repo", diff)
        self.assertEqual(changes, {"/repo/Caller.java": {5, 6, 7}, "/repo/Gl.java": {23}})
        reports = ["Gl.java:2:5: existing [NestedClass]", "Gl.java:23:5: new [SingleCallerHelper]"]
        self.assertEqual(
            checkstyle_edit.filter_method_violations("/repo/Gl.java", reports, "HEAD", changes),
            reports[1:],
        )

    def test_new_deleted_moved_and_modified(self):
        diff = """diff --git Gone.java Gone.java
deleted file mode 100644
--- Gone.java
+++ /dev/null
@@ -1 +0,0 @@
-class Gone {}
diff --git New.java New.java
new file mode 100644
--- /dev/null
+++ New.java
@@ -0,0 +1 @@
+class New {}
diff --git old/Existing.java new/Existing.java
similarity index 100%
rename from old/Existing.java
rename to new/Existing.java
diff --git Keep.java Keep.java
--- Keep.java
+++ Keep.java
@@ -2 +2 @@
-    int VALUE;
+    int Value;
@@ -5 +4,0 @@
-    int removed;
"""
        self.assertEqual(
            java_additions("/repo", diff),
            {"/repo/New.java": None, "/repo/new/Existing.java": set(), "/repo/Keep.java": {2}},
        )

        self.assertEqual(
            java_additions("/repo", diff, probe=True),
            {"/repo/New.java": {1}, "/repo/new/Existing.java": set(), "/repo/Keep.java": {2, 4, 5}},
        )

    def test_single_edit_uses_checkout_comparison(self):
        with (
            patch("checkstyle_edit.subprocess.run") as git,
            patch("checkstyle_edit.changed_sources") as changes,
        ):
            git.return_value.stdout = "/repo\n"
            changes.return_value = {"/repo/module/Gl.java": {18}}
            self.assertEqual(checkstyle_edit.added_lines("/repo/module/Gl.java", "fork"), {18})
            changes.assert_called_once_with("/repo", "fork")
