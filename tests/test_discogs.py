"""Discogs's markup in Kodi's descriptions made readable: names kept, numbers looked up once and kept, links and
formatting gone."""

import io
import json
import os
from unittest import mock
from urllib.error import HTTPError, URLError

from fake_kodi import kodi
from support import KodiTestCase, load_addon_module

discogs = load_addon_module("discogs")

DRE = ("Dr. Dre is the stage name of [a251429] (born February 18, 1965), an American record producer.\n\n"
       "He was a member of the [a1458] and [a13726] In 1991, following his departure from N.W.A. and [l7801], "
       "Dre co-founded [l19737].")
NAMES = {"a251429": "Andre Romelle Young", "a1458": "World Class Wreckin' Cru", "a13726": "N.W.A",
         "l7801": "Ruthless Records", "l19737": "Death Row Records"}


class Response(io.BytesIO):
    def __init__(self, answer, left=20):
        super().__init__(json.dumps(answer).encode("utf-8"))
        self.headers = {"X-Discogs-Ratelimit-Remaining": str(left)}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeDiscogs:
    """Discogs's API for the tests: {"artists/251429": {"name": ...}}; a missing one is 404."""

    def __init__(self, answers, left=20):
        self.answers, self.left, self.asked = answers, left, []

    def __call__(self, request, timeout=None):
        path = request.full_url.split("api.discogs.com/")[1]
        self.asked.append((path, request.get_header("User-agent")))
        if isinstance(self.answers, Exception):
            raise self.answers
        if path not in self.answers:
            raise HTTPError(request.full_url, 404, "Not Found", {}, None)
        return Response(self.answers[path], self.left)


def answers_for(names):
    paths = {"a": "artists", "l": "labels", "m": "masters", "r": "releases"}
    return {f"{paths[ref[0]]}/{ref[1:]}": ({"name": name} if ref[0] in "al" else {"title": name})
            for ref, name in names.items()}


class ReadableTest(KodiTestCase):
    def test_numbers_become_their_names(self):
        self.assertEqual(discogs.readable(DRE, NAMES),
                         "Dr. Dre is the stage name of Andre Romelle Young (born February 18, 1965), an American "
                         "record producer.\n\nHe was a member of the World Class Wreckin' Cru and N.W.A In 1991, "
                         "following his departure from N.W.A. and Ruthless Records, Dre co-founded Death Row Records.")

    def test_an_unknown_number_is_left_out_tidily(self):
        self.assertEqual(discogs.readable("The stage name of [a251429] (born 1965), with [l7801].", {}),
                         "The stage name of (born 1965), with.")
        self.assertEqual(discogs.readable("Produced by [a=251429] ([a99]).", {}), "Produced by.")

    def test_every_form_of_a_reference(self):
        names = {"a251429": "Andre Young", "m573528": "Violator", "r24780749": "Speak & Spell", "l7801": "Mute"}
        self.assertEqual(discogs.readable("[a=251429], [A251429], [m=573528], [r24780749], [L7801]", names),
                         "Andre Young, Andre Young, Violator, Speak & Spell, Mute")

    def test_names_already_there_are_kept_without_discogss_numbering(self):
        self.assertEqual(discogs.readable("With [a=Gong (2)] on [l=Virgin] and [A=Philipp Dammann] on [L=Decca].", {}),
                         "With Gong on Virgin and Philipp Dammann on Decca.")

    def test_links_and_formatting_go(self):
        text = ("[b]Members:[/b] [i]Dave Gahan[/i], [u]Martin Gore[/u]. See "
                "[url=https://www.discogs.com/master/898685-Blur-No-Distance-Left-To-Run]the film[/url] and "
                "[URL]https://example.org[/URL].")
        self.assertEqual(discogs.readable(text, {}),
                         "Members: Dave Gahan, Martin Gore. See the film and https://example.org.")

    def test_wikipedias_citation_marks_go_but_real_brackets_stay(self):
        self.assertEqual(discogs.readable("A hit.[16] Not proven.[citation needed] Active [1990-1991], [1990], "
                                          "[2:42] and [...]", {}),
                         "A hit. Not proven. Active [1990-1991], [1990], [2:42] and [...]")

    def test_a_text_without_markup_is_unchanged(self):
        text = "English electronic music band formed in 1980.\n\nNamed after a magazine."
        self.assertIs(discogs.readable(text, {}), text)
        self.assertEqual(discogs.readable("", {}), "")

    def test_references_in_order_each_once(self):
        self.assertEqual(discogs.references(DRE + " [a=251429] [m=573528]"),
                         ["a251429", "a1458", "a13726", "l7801", "l19737", "m573528"])


class DiscogsNamesTest(KodiTestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeDiscogs(answers_for(NAMES))
        for name, value in (("urlopen", self.fake), ("time", mock.Mock(wraps=discogs.time))):
            patcher = mock.patch.object(discogs, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sleeps = []
        discogs.time.sleep = self.sleeps.append
        discogs.time.time = lambda: 1000.0
        self.names = discogs.DiscogsNames(kodi.profile_dir)

    def wait(self):
        if self.names.thread:
            self.names.thread.join(5)

    def stored(self):
        with open(os.path.join(kodi.profile_dir(), discogs.NAMES_FILE), encoding="utf-8") as handle:
            return json.load(handle)

    def test_looked_up_once_kept_for_good(self):
        first = self.names.readable(DRE, "the artist 'A. Joyner'")
        self.assertNotIn("[", first)  # at once: readable, the numbers left out
        self.assertIn("the stage name of (born", first)
        self.wait()
        self.assertEqual(self.names.arrived, "the artist 'A. Joyner'")
        self.assertEqual(self.stored(), NAMES)
        self.assertEqual(self.names.readable(DRE, "the artist 'A. Joyner'"), discogs.readable(DRE, NAMES))
        self.assertEqual(len(self.fake.asked), 5)
        later = discogs.DiscogsNames(kodi.profile_dir)  # another start of the service: read from the file
        self.assertEqual(later.readable(DRE, "the artist 'A. Joyner'"), discogs.readable(DRE, NAMES))
        self.assertIsNone(later.thread)
        self.assertEqual(len(self.fake.asked), 5)

    def test_only_the_number_and_a_program_name_go_to_discogs(self):
        self.names.readable("[a251429]", "the artist 'A. Joyner'")
        self.wait()
        self.assertEqual(self.fake.asked, [("artists/251429", discogs.USER_AGENT)])
        self.assertEqual(discogs.USER_AGENT, "Incipit/1.0 +https://kodi.tv")

    def test_names_and_titles_as_discogs_gives_them(self):
        self.fake.answers = {"artists/1": {"name": "Gong (2)"}, "masters/2": {"title": "Violator"},
                             "releases/3": {"title": "Speak & Spell"}, "labels/4": {"name": "Mute"}}
        self.assertEqual(self.names.readable("[a1] [m=2] [r3] [l4]", "x"), "")
        self.wait()
        self.assertEqual(self.names.readable("[a1] [m=2] [r3] [l4]", "x"), "Gong Violator Speak & Spell Mute")

    def test_a_number_discogs_doesnt_know_is_not_asked_again(self):
        self.names.readable("Founded by [a999].", "x")
        self.wait()
        self.assertEqual(self.stored(), {"a999": ""})
        self.assertEqual(self.names.readable("Founded by [a999].", "x"), "Founded by.")
        self.wait()
        self.assertEqual(len(self.fake.asked), 1)

    def test_it_waits_when_discogs_has_few_left_in_its_minute(self):
        self.fake.left = 3
        self.names.readable("[a251429] [a1458]", "x")
        self.wait()
        self.assertEqual(self.sleeps, [discogs.PAUSE, discogs.PAUSE])

    def test_too_many_requests_waits_and_goes_on(self):
        calls = []
        real = self.fake

        def busy_once(request, timeout=None):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
            return real(request, timeout)
        discogs.urlopen = busy_once
        self.names.readable("[a251429]", "x")
        self.wait()
        self.assertEqual(self.sleeps, [discogs.BUSY_PAUSE])
        self.assertEqual(self.stored(), {"a251429": "Andre Romelle Young"})

    def test_unreachable_discogs_is_tried_again_later(self):
        self.fake.answers = URLError("no network")
        self.names.readable(DRE, "x")
        self.wait()
        self.assertFalse(os.path.exists(os.path.join(kodi.profile_dir(), discogs.NAMES_FILE)))
        self.assertEqual(self.names.arrived, "")
        self.assertIn("couldn't be asked about a251429", kodi.log_text())
        self.fake.answers = answers_for(NAMES)
        self.names.readable(DRE, "x")
        self.assertIsNone(self.names.thread.join(5))
        self.assertEqual(len(self.fake.asked), 1)  # not within RETRY_SECONDS
        discogs.time.time = lambda: 1000.0 + discogs.RETRY_SECONDS
        self.names.readable(DRE, "x")
        self.wait()
        self.assertEqual(self.stored(), NAMES)

    def test_the_listeners_token_goes_with_each_look_up(self):
        seen = []
        real = self.fake

        def with_token(request, timeout=None):
            seen.append(request.get_header("Authorization"))
            return real(request, timeout)
        discogs.urlopen = with_token
        self.names.token_of = lambda: " abc123 "
        self.names.readable("[a251429] [l7801]", "x")
        self.wait()
        self.assertEqual(seen, ["Discogs token=abc123"] * 2)
        self.assertNotIn("abc123", kodi.log_text())

    def test_refused_without_a_token_asked_again_once_one_is_given(self):
        kodi.settings["log_screen"] = "true"
        token = [""]
        self.names.token_of = lambda: token[0]
        self.fake.answers = HTTPError("https://api.discogs.com/artists/251429", 401, "Unauthorized", {}, None)
        self.names.readable(DRE, "x")
        self.wait()
        self.assertEqual(len(self.fake.asked), 1)  # the rest not asked: it would be refused too
        self.assertIn("Discogs refused the look-up of a251429 (401 Unauthorized) without a personal access token; "
                      "5 name(s) left out.", kodi.log_text())
        discogs.time.time = lambda: 1000.0 + discogs.RETRY_SECONDS  # however long: not without a token
        self.names.readable(DRE, "x")
        self.names.thread.join(5)
        self.assertEqual(len(self.fake.asked), 1)
        token[0] = "abc123"
        self.fake.answers = answers_for(NAMES)
        self.names.readable(DRE, "x")
        self.wait()
        self.assertEqual(self.stored(), NAMES)

    def test_without_look_up_nothing_is_asked(self):
        self.assertEqual(self.names.readable("By [a251429] and [a=Gong].", "x", look_up=False), "By and Gong.")
        self.assertIsNone(self.names.thread)
        self.assertEqual(self.fake.asked, [])

    def test_the_log_tells_what_was_looked_up(self):
        kodi.settings["log_screen"] = "true"
        self.names.readable("[a251429] [a999]", "the artist 'A. Joyner'")
        self.wait()
        log = kodi.log_text()
        self.assertIn("[screen] Discogs names: the artist 'A. Joyner' has 2 name(s) only as Discogs numbers "
                      "(a251429, a999); looked up on Discogs.", log)
        self.assertIn("Discogs names: a251429 is 'Andre Romelle Young'.", log)
        self.assertIn("Discogs names: a999 is unknown to Discogs; left out.", log)
        self.assertIn("Discogs names: done for the artist 'A. Joyner': 1 name(s), 1 unknown", log)
