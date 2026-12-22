"""Pictures in a folder with letters outside plain English, like a user named Jérôme."""

import cv2
import numpy as np

from farmbot import imagefile
from farmbot.vision import TemplateLibrary


def test_a_picture_is_saved_and_read_in_an_accented_folder(tmp_path):
    folder = tmp_path / "Jérôme" / "Téléchargements" / "用户"
    folder.mkdir(parents=True)
    image = np.random.default_rng(1).integers(0, 255, (20, 30, 3), np.uint8)
    assert imagefile.write(folder / "x.png", image)
    assert np.array_equal(imagefile.read(folder / "x.png"), image)
    assert imagefile.read(folder / "x.png", cv2.IMREAD_GRAYSCALE).shape == (20, 30)
    assert imagefile.read(folder / "missing.png") is None


def test_the_bots_pictures_load_from_an_accented_folder(tmp_path):
    folder = tmp_path / "Jérôme" / "templates"
    (folder / "buttons").mkdir(parents=True)
    imagefile.write(folder / "buttons" / "next.png", np.full((8, 8, 3), 200, np.uint8))
    library = TemplateLibrary(folder)
    assert library._load(folder / "buttons" / "next.png").shape == (8, 8, 3)
