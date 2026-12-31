"""Pictures from a notebook's repo, and nothing else from it."""
import pytest

from tests.conftest import NOTEBOOK_ID, PIXEL

FILES = f"/api/notebooks/{NOTEBOOK_ID}/files"


def test_images_are_served(gallery):
    browser = gallery()
    image = browser.get(f"{FILES}/images/pixel.png")
    assert image.content == PIXEL and image.headers["content-type"] == "image/png"
    drawing = browser.get(f"{FILES}/images/drawing.svg")
    assert "sandbox" in drawing.headers["content-security-policy"]
    assert f'filesUrl:     "{FILES}/notebooks/"' in browser.get(f"/notebook/{NOTEBOOK_ID}").text


@pytest.mark.parametrize("path", [
    "notebooks/data.txt", "notebooks/analysis.ipynb", ".git/config", "images", "", "images/none.png",
    "images/secret.png", "..%2f..%2fconfig.yaml", "%2fetc%2fpasswd", "images/pixel.png%00",
])
def test_nothing_else_is(gallery, path):
    assert gallery().get(f"{FILES}/{path}").status_code == 404


def test_unknown_notebook(gallery):
    assert gallery().get("/api/notebooks/none/files/images/pixel.png").status_code == 404
