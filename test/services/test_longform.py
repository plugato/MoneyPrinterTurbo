import os
import subprocess
import tempfile
import unittest
from unittest import mock

from PIL import Image

from app.estudio import longform, publisher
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


class LongformTests(unittest.TestCase):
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

    def test_plan_mixes_footage_and_images(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "Black Clover"))
            _fake_episode(os.path.join(root, "Black Clover"), "Black Clover - 020.mp4")
            img = os.path.join(root, "a.jpg")
            Image.new("RGB", (100, 100), "red").save(img)
            secs = [{"titulo": "Intro", "narracao": "Frase um. Frase dois.",
                     "momentos": [{"episodio": 20, "minuto": 0.1, "tela": "x", "fala": "não sei ler"}]},
                    {"titulo": "1 · Outra", "narracao": "Frase três. Frase quatro.", "momentos": []}]
            cues = [(0, 3, "Frase um."), (3, 6, "Frase dois."), (6, 9, "Frase três."), (9, 12, "Frase quatro.")]
            times = [(0.0, 6.0), (6.0, 12.0)]
            task_dir = os.path.join(root, "task")
            os.makedirs(task_dir)
            with mock.patch.object(episodes, "root", return_value=root), \
                    mock.patch.object(trechos_short, "ask_json", return_value={"0.0": 0}), \
                    mock.patch.object(longform.researcher, "research", return_value={"reais": []}), \
                    mock.patch.object(longform.scene_matcher, "build_catalog",
                                      return_value=[{"caminho": img, "tipo": "capa", "nome": "capa"}]), \
                    mock.patch.object(longform.scene_matcher, "_ask_editor", side_effect=lambda c, s, t: [0] * len(s)), \
                    mock.patch.object(longform.anime_images, "collection_meta", return_value=[]), \
                    mock.patch.object(longform.fandom, "images", return_value=[]):
                item = {"id": 1, "anime": "Black Clover", "tema": "t"}
                scenes, info = longform.plan_scenes(item, secs, cues, times, 12.0, task_dir, root, "", "txt")
            self.assertEqual(info["trechos"], 1)
            self.assertTrue(scenes[0][0].endswith(".mp4"))  # seção com momento → trecho contínuo
            self.assertEqual(scenes[-1][0], img)  # seção sem momento → imagem (blocos iguais juntos)
            self.assertAlmostEqual(sum(d for _, d in scenes), 12.3, places=1)

    def test_narrate_splits_refused_part(self):
        from pydub import AudioSegment

        secs = [{"titulo": "Intro", "narracao": "Primeira frase."}, {"titulo": "1 · A", "narracao": "Segunda frase."}]

        def fake_tts(text, voice_name, voice_rate, voice_file, voice_volume):
            if "\n\n" in text:
                return None  # parte inteira recusada
            AudioSegment.silent(duration=1000).export(voice_file, format="mp3", bitrate="192k")
            return object()

        with tempfile.TemporaryDirectory() as d, mock.patch.object(longform.voice, "tts", side_effect=fake_tts), \
                mock.patch.object(longform.time, "sleep"):
            audio, cues, times, total = longform.narrate(secs, d, "gemini:Leda")
            self.assertTrue(os.path.isfile(audio))
        self.assertEqual(len(times), 2)
        self.assertGreater(times[1][0], times[0][0])
        self.assertEqual(len(cues), 2)

    def test_chapters_and_description(self):
        secs = [{"titulo": "Introdução"}, {"titulo": "1 · O pássaro"}, {"titulo": "2 · Curto"}, {"titulo": "Conclusão"}]
        times = [(0, 22.4), (22.4, 65), (65, 70), (70, 100)]
        chaps = longform.chapters(secs, times)
        # "Conclusão" começa só 5 s depois de "2 · Curto": fica fora (YouTube pede 10 s).
        self.assertEqual(chaps, [("0:00", "Introdução"), ("0:22", "1 · O pássaro"), ("1:05", "2 · Curto")])
        self.assertTrue(all(longform._to_sec(b[0]) - longform._to_sec(a[0]) >= 10 for a, b in zip(chaps, chaps[1:])))
        desc = longform.description({"descricao": "D", "fontes": ["ep 20"]}, "Black Clover", chaps)
        self.assertIn("0:00 Introdução", desc)
        self.assertIn("sem áudio original", desc)

    def test_long_slot_is_weekly(self):
        with mock.patch.object(publisher.settings, "load",
                               return_value={"longo_dia": 5, "longo_hora": "15:00", "timezone": "America/Sao_Paulo"}), \
                mock.patch.object(publisher, "taken_slots", return_value=set()):
            slot = publisher.next_free_long_slot()
        from datetime import datetime
        self.assertEqual(datetime.fromisoformat(slot).weekday(), 5)
        self.assertTrue(slot.endswith("T15:00:00"))


if __name__ == "__main__":
    unittest.main()
