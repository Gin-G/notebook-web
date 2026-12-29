import nbformat
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook

from app.notebook_fetcher import _read_notebook


def read(tmp_path, first):
    path = tmp_path / "n.ipynb"
    nbformat.write(new_notebook(cells=[new_markdown_cell(first), new_code_cell("1")]), path)
    return [c.source for c in _read_notebook(path).cells]


def test_front_matter_is_hidden_without_renumbering_cells(tmp_path):
    assert read(tmp_path, "---\ntitle: T\ntags:\n  - a\n---\n# Real title") == ["# Real title", "1"]
    assert read(tmp_path, "---\ntitle: T\n---") == ["", "1"]


def test_other_markdown_is_untouched(tmp_path):
    for text in ("# Title\n\n---\ntext\n---\n", "---\nnever closed", "--- a\nb\n---\n"):
        assert read(tmp_path, text) == [text, "1"]
