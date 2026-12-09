"""Kodi's context menu entries "Create Incipit mix" and "Start Incipit radio" on every song (roadmap I56: the add-on's
own songs, Now playing's entries, files outside the library) and on an album, an artist or a genre (roadmap I57: from
the song most typical of it by sound)."""

import os
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from fake_kodi import ADDON_DIR, ListItem, kodi
from support import SourceTestCase, context_mix, context_radio, main, plugin_query

from soundprint import client

SONGS = [f"D:\\music\\Air\\Moon Safari (1998)\\{n:02d} Song {n}.mp3" for n in range(1, 5)]
OTHER = "D:\\music\\Neu!\\Neu! (1972)\\01 Hallogallo.mp3"


def song_item(url="", path=""):
    item = ListItem("Song", path=path)
    item.getMusicInfoTag().setURL(url)
    return item


def collection_item(kind, dbid, name):
    item = ListItem(name)
    item.getMusicInfoTag().setMediaType(kind)
    item.getMusicInfoTag().setDbId(dbid, kind)
    return item


class ContextCase(SourceTestCase):
    def setUp(self):
        super().setUp()
        kodi.settings.update(log_mixing="true", log_radio="true")
        for n, song in enumerate(SONGS, start=1):
            kodi.library.add_song(song, title=f"Song {n}", artist="Air", album="Moon Safari", albumid=7,
                                  artistid=[3], genreid=[11, 12])
        kodi.library.add_song(OTHER, title="Hallogallo", artist="Neu!", albumid=8, artistid=[4], genreid=[12])

    def run_item(self, module, list_item):
        with mock.patch.object(sys, "listitem", list_item, create=True):
            module.main()


class EverySongTest(ContextCase):
    def test_the_entries_are_offered_on_songs_albums_artists_genres_and_audio_files(self):
        root = ET.parse(os.path.join(ADDON_DIR, "addon.xml")).getroot()
        conditions = [item.findtext("visible") for item in root.iter("item")]
        self.assertEqual(len(conditions), 2)
        for condition in conditions:
            for kind in ("song", "album", "artist", "genre"):
                self.assertIn(f"String.IsEqual(ListItem.DBTYPE,{kind})", condition)
            self.assertIn("String.IsEqual(ListItem.FileExtension,flac)", condition)
            self.assertIn("!ListItem.IsFolder", condition)

    def test_the_addons_mix_songs_are_songs_to_kodi(self):
        cache_path = self.save_mix(SONGS)
        self.run_plugin(action="browse_saved_mix", cache_path=cache_path)
        tracks = [item for _url, item, _folder in kodi.directory_items if item.getProperty("MusicIP.MixAction.Remove")]
        self.assertEqual(len(tracks), len(SONGS))
        self.assertEqual({item.getMusicInfoTag().getMediaType() for item in tracks}, {"song"})
        self.assertEqual(tracks[1].getMusicInfoTag().getURL(), SONGS[1])

    def test_now_playings_entries_of_a_mix_are_songs_to_kodi(self):
        items = main.play_tracks_as_music_playlist(SONGS)
        self.assertEqual({item.getMusicInfoTag().getMediaType() for item in items}, {"song"})
        self.assertEqual(items[2].getMusicInfoTag().getURL(), SONGS[2])

    def test_a_mix_from_an_entry_kodi_queued_from_a_mix_listing(self):
        entry = main.addon_url(action="play_track", path=SONGS[2])
        self.run_item(context_mix, song_item(url=entry))
        self.assertEqual(plugin_query(kodi.builtins[-1])["seed"], SONGS[2])

    def test_a_song_without_url_is_taken_by_its_path(self):
        self.run_item(context_radio, song_item(path=OTHER))  # a playlist entry or a file outside the library
        self.assertEqual(plugin_query(kodi.builtins[-1]), {"action": "radio_start_seed", "seed": OTHER})

    def test_no_song_behind_a_library_node(self):
        self.run_item(context_mix, song_item(path="musicdb://songs/"))
        self.assertNotified("does not provide a usable song URL")


class CollectionTest(ContextCase):
    def setUp(self):
        super().setUp()
        self.typical_calls = []
        patcher = mock.patch.object(main.soundprint, "typical", self.typical)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.typical_answer = {"seed": SONGS[2], "similarity": 0.93, "analysed": 4, "listed": 4, "seconds": 0.4}
        self.typical_error = None

    def typical(self, data, userdata, paths, runner=None):
        self.typical_calls.append(list(paths))
        if self.typical_error:
            raise self.typical_error
        return self.typical_answer

    def test_the_context_item_hands_an_album_to_the_addon(self):
        kodi.settings["playlist_size"] = "30"
        self.run_item(context_mix, collection_item("album", 7, "Moon Safari"))
        command = kodi.builtins[-1]
        self.assertTrue(command.startswith("RunPlugin(plugin://plugin.audio.incipit/?"), command)
        self.assertEqual(plugin_query(command), {"action": "mix_from_collection", "kind": "album", "id": "7",
                                                 "name": "Moon Safari", "size": "30"})
        self.run_item(context_radio, collection_item("artist", 3, "Air"))
        self.assertEqual(plugin_query(kodi.builtins[-1]), {"action": "radio_start_collection", "kind": "artist",
                                                           "id": "3", "name": "Air"})

    def test_kodis_id_from_the_list_when_the_tag_has_none(self):
        item = ListItem("Electronic")
        kodi.info_labels.update({"ListItem.DBTYPE": "genre", "ListItem.DBID": "12"})
        self.run_item(context_mix, item)
        self.assertEqual(plugin_query(kodi.builtins[-1])["id"], "12")

    def test_a_mix_from_an_album_is_its_most_typical_songs_mix(self):
        self.run_plugin(action="mix_from_collection", kind="album", id="7", name="Moon Safari", size="20")
        self.assertEqual(self.typical_calls, [SONGS])  # the album's songs, not the other album's
        command = kodi.builtins[-1]
        self.assertTrue(command.startswith("ActivateWindow(Music,plugin://plugin.audio.incipit/?"), command)
        query = plugin_query(command)
        self.assertEqual((query["action"], query["seed"], query["size"]), ("browse_mix", SONGS[2], "20"))
        self.assertNotified("Mix from Moon Safari")
        self.assertIn("the most typical by sound of its 4 songs", kodi.log_text())

    def test_a_genre_is_every_song_with_it(self):
        self.run_plugin(action="mix_from_collection", kind="genre", id="12", name="Electronic")
        self.assertEqual(self.typical_calls, [SONGS + [OTHER]])

    def test_a_station_from_an_artist(self):
        self.source.set_mix(SONGS[2], SONGS[2:] + SONGS[:2])
        self.run_plugin(action="radio_start_collection", kind="artist", id="3", name="Air")
        self.assertEqual(main.get_radio_state()["seed"], SONGS[2])
        self.assertIn("Seed from the artist 'Air'", kodi.log_text())

    def test_one_song_needs_no_sound_engine(self):
        self.run_plugin(action="mix_from_collection", kind="album", id="8", name="Neu!")
        self.assertEqual(self.typical_calls, [])
        self.assertEqual(plugin_query(kodi.builtins[-1])["seed"], OTHER)

    def test_none_analysed_says_so(self):
        self.typical_error = client.SoundprintError(client.NOT_ANALYSED, "no sound print")
        self.run_plugin(action="mix_from_collection", kind="album", id="7", name="Moon Safari")
        self.assertNotified("None of the 4 songs of Moon Safari has a sound print yet.")
        self.assertFalse(any(command.startswith("ActivateWindow") for command in kodi.builtins))

    def test_an_empty_or_unknown_collection(self):
        self.run_plugin(action="mix_from_collection", kind="album", id="99", name="Nothing")
        self.assertNotified("Nothing has no songs in the library.")
        self.run_plugin(action="radio_start_collection", kind="playlist", id="1", name="x")
        self.assertNotified("Kodi did not say which playlist this is.")


if __name__ == "__main__":
    unittest.main()
