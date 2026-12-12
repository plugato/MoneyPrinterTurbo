import json
import os
import tempfile
import unittest
from unittest import mock

from app.services import anime_images, fandom, researcher


def _page(title, src, w=1200, h=900, index=1):
    return {"title": title, "index": index, "original": {"source": src, "width": w, "height": h}}


class FandomTests(unittest.TestCase):
    def test_candidates(self):
        c = fandom._candidates(["Jujutsu Kaisen 2nd Season"])
        self.assertEqual(c[:2], ["jujutsukaisen", "jujutsu-kaisen"])

    def test_images_main_page_and_episode(self):
        exact = _page("Going Merry", "https://x/Going_Merry_Infobox.png")
        found = [_page("Going Merry", "https://x/Going_Merry_Infobox.png"),
                 _page("Episode 312", "https://x/Episode_312.png", 1280, 720, 2),
                 _page("Usopp", "https://x/Usopp.png", index=3)]
        with mock.patch.object(fandom, "_exact", return_value=exact), \
                mock.patch.object(fandom, "_search", return_value=found):
            out = fandom.images("https://onepiece.fandom.com", "Going Merry", 2)
        self.assertEqual([t for t, _ in out], ["Going Merry", "Episode 312"])

    def test_skips_icons_and_small(self):
        self.assertEqual(fandom._good(_page("A", "https://x/Some_Logo.png")), "")
        self.assertEqual(fandom._good(_page("A", "https://x/a.png", 200, 200)), "")
        self.assertTrue(fandom._good(_page("A", "https://x/a.png")))

    def test_download_sends_referer(self):
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"img"

        def fake(req, timeout):
            seen.update(dict(req.header_items()))
            return Resp()

        with mock.patch.object(fandom.urllib.request, "urlopen", side_effect=fake):
            fandom.download("https://static.wikia.nocookie.net/onepiece/images/a.png")
        self.assertEqual(seen.get("Referer"), "https://onepiece.fandom.com/")


class ResearcherWikiTests(unittest.TestCase):
    def test_universe_items_and_second_character_image(self):
        with tempfile.TemporaryDirectory() as folder:
            open(os.path.join(folder, "00.jpg"), "wb").close()
            with open(os.path.join(folder, anime_images.META_FILE), "w") as fh:
                json.dump({"busca": ["One Piece"], "imagens": [
                    {"arquivo": "00.jpg", "tipo": "personagem", "nome": "Usopp"}]}, fh)
            items = [{"nome": "Going Merry", "tipo": "universo"}, {"nome": "Usopp", "tipo": "personagem"}]

            def fake_images(wiki, term, n):
                return {"Going Merry": [("Going Merry", "u1"), ("Episode 312", "u2")],
                        "Usopp": [("Usopp", "u3")]}[term][:n]

            def fake_compose(raw, path, max_aspect=None):
                open(path, "wb").close()

            with mock.patch.object(researcher.llm, "_generate_response", return_value=json.dumps(items)), \
                    mock.patch.object(researcher.fandom, "find_wiki", return_value="https://w"), \
                    mock.patch.object(researcher.fandom, "images", side_effect=fake_images), \
                    mock.patch.object(researcher.fandom, "download", return_value=b""), \
                    mock.patch.object(researcher.anime_images, "_compose", side_effect=fake_compose):
                report = researcher.research("roteiro", "One Piece", folder)
            self.assertEqual(report["cenas"], ["Going Merry", "Going Merry (Episode 312)"])
            self.assertEqual(report["novos"], ["Usopp (anime)"])
            names = {m["nome"]: m for m in anime_images.collection_meta(folder)}
            self.assertEqual(names["Going Merry"]["tipo"], "cena")
            self.assertEqual(names["Usopp (anime)"]["tipo"], "personagem")
            self.assertTrue(os.path.isfile(names["Usopp"]["caminho"]))  # original mantido


if __name__ == "__main__":
    unittest.main()
