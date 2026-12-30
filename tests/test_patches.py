"""Overlay precedence, context matching and patch failures."""

import pytest

from blood_gbc import CompileError
from blood_gbc.native.patches import Tree, apply_patch


def test_overlays_precede_ordered_patches():
    tree = Tree({"src/player.c": "old\n"})
    tree.merge(
        [
            ("early", {"src/player.c.patch": "@@ -1 +1,2 @@\n-new\n+A\n+B\n"}),
            ("override", {"src/player.c": "new\n"}),
            ("late", {"src/player.c.patch": "@@ -2 +2 @@\n-B\n+C\n"}),
        ]
    )
    assert tree.files == {"src/player.c": "A\nC\n"}
    assert tree.owners == {"src/player.c": "late"}
    assert [patch["plugin"] for patch in tree.patches] == ["early", "late"]


def test_relocated_hunks_and_last_newline():
    diff = """--- a/f.c
+++ b/f.c
@@ -1,2 +1,3 @@ some function
 top
+A
 mid
@@ -4 +5 @@
-last
\\ No newline at end of file
+done
"""
    assert apply_patch("prev\ntop\nmid\nnext\nlast", diff) == "prev\ntop\nA\nmid\nnext\ndone\n"
    assert apply_patch("old\n", "@@ -1 +1 @@\n-old\n+new\n\\ No newline at end of file\n") == "new"


def test_insert_and_remove():
    assert apply_patch("", "@@ -0,0 +1 @@\n+first\n") == "first\n"
    assert apply_patch("a\nb\n", "@@ -1,0 +2 @@\n+next\n") == "a\nnext\nb\n"
    assert apply_patch("a\nb\n", "@@ -1 +0,0 @@\n-a\n") == "b\n"


@pytest.mark.parametrize(
    "diff",
    [
        "",
        "patch",
        "@@ -1 +1 @@\n-x\n+y\n",
        "@@ -7 +7 @@\n-a\n+y\n",
        "@@ -1,2 +1 @@\n-a\n+y\n",
        "@@ -1 +1 @@\n-a\n+y\n--- file\n+++ file\n@@ -1 +1 @@\n-a\n+x\n",
        "@@ -9,0 +10 @@\n+x\n",
        "@@ -0 +1 @@\n-a\n+a\n",
        "@@ -1 +1 @@\n-a\n+y\n@@ -1 +1 @@\n-y\n+z\n",
    ],
)
def test_conflicting_malformed_or_ambiguous_patch(diff):
    with pytest.raises(CompileError):
        apply_patch("a\na\n", diff)


def test_overlay_conflict_and_missing_base():
    tree = Tree({})
    tree.merge([("one", {"src/a.c": "text"}), ("two", {"src/a.c": "again"})])
    assert tree.warnings == ["plugin two: src/a.c replaces one"]
    with pytest.raises(CompileError, match="--engine"):
        tree.merge([("three", {"src/missing.c.patch": "ignored"})])
    with pytest.raises(CompileError, match="path"):
        tree.merge([("four", {"../escape.c.patch": "unused"})])
