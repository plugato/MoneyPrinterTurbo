import os
import subprocess
import tempfile
import unittest
from unittest import mock

from app.services import episodes, trechos_short


def _fake_episode(folder: str, name: str, seconds: int = 40) -> str:
    path = os.path.join(folder, name)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=size=640x360:rate=24:duration={seconds}", "-c:v", "libx264", path], check=True)
    with open(os.path.splitext(path)[0] + ".srt", "w") as fh:
        fh.write("1\n00:00:05,000 --> 00:00:07,000\nEu não sei ler esse grimório.\n\n"
                 "2\n00:00:20,000 --> 00:00:22,000\nO pássaro voltou.\n\n")
    return path


class EpisodesTests(unittest.TestCase):
    def test_library_subtitles_and_cut(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "Black Clover"))
            ep = _fake_episode(os.path.join(root, "Black Clover"), "Black Clover - 020.mp4")
            with mock.patch.object(episodes, "root", return_value=root):
                lib = episodes.find_anime("Black Clover")
                self.assertEqual(list(lib["episodios"]), [20])
                subs, origem = episodes.subtitles(ep, transcribe=False)
                self.assertEqual(origem, "arquivo")
                self.assertEqual(subs[0][2], "Eu não sei ler esse grimório.")
                self.assertEqual(episodes.subtitle_status(ep), "pronta")
            out = os.path.join(root, "c.mp4")
            episodes.cut(ep, 4.6, 3.0, out, (320, 180))
            self.assertAlmostEqual(episodes.duration(out), 3.0, delta=0.15)


class LocateMomentsTests(unittest.TestCase):
    def test_locate_by_subtitle_line(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "Black Clover"))
            ep = _fake_episode(os.path.join(root, "Black Clover"), "Black Clover - 020.mp4")
            secs = [{"titulo": "Intro", "narracao": "x", "momentos": [
                {"episodio": 20, "minuto": 0.1, "tela": "Julius", "fala": "não sei ler"},
                {"episodio": 99, "minuto": 1, "tela": "sem arquivo", "fala": None}]}]
            with mock.patch.object(episodes, "root", return_value=root), \
                    mock.patch.object(trechos_short, "ask_json", return_value={"0.0": 0}):
                found = trechos_short.locate_moments("Black Clover", secs)
            self.assertEqual(list(found), ["0.0"])
            self.assertEqual(found["0.0"]["arquivo"], ep)
            self.assertAlmostEqual(found["0.0"]["inicio"], 4.6, places=2)
