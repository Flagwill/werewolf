import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from werewolf.agents import DemoAgent
from werewolf.engine import Game
from werewolf.server import Application, Session, handler_for
from werewolf.storage import ArchiveStore


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.app = Application(ArchiveStore(Path(cls.temp.name), Path(cls.temp.name)/"none"))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(cls.app))
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.temp.cleanup()

    def request(self, path, data=None, headers=None):
        request = urllib.request.Request(self.url+path, data=json.dumps(data).encode() if data is not None else None, headers=headers or {"Content-Type":"application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def create(self):
        return self.request('/api/games', {"provider":"demo", "seed":42, "discussion_rounds":1, "ruleset":"classic"})

    def wait_idle(self, game_id):
        for _ in range(200):
            game = self.request('/api/games/'+game_id)
            if not game["busy"]:
                return game
            time.sleep(.02)
        self.fail("background worker did not complete")

    def test_create_step_export_and_replay(self):
        game = self.create()
        game_id = game["id"]
        self.assertEqual(game["provider"], "demo")
        self.assertFalse(any("role" in p for p in game["players"]))
        self.request(f'/api/games/{game_id}/action', {"action":"step"})
        game = self.wait_idle(game_id)
        self.assertEqual(game["decisions"], 1)
        god = self.request(f'/api/games/{game_id}?perspective=god')
        self.assertTrue(all("role" in p for p in god["players"]))
        exported = self.request(f'/api/games/{game_id}/export')
        self.assertNotIn("snapshot", exported)
        replayed = self.request(f'/api/archives/{game_id}?cursor=0')
        self.assertEqual(replayed["decisions"], 0)
        self.assertTrue(replayed["can_resume"])
        self.assertFalse(any("role" in p for p in replayed["players"]))
        self.assertIn(game_id, [g["id"] for g in self.request('/api/archives')])

    def test_auto_pause_resume_complete(self):
        game_id = self.create()["id"]
        self.request(f'/api/games/{game_id}/action', {"action":"run"})
        self.request(f'/api/games/{game_id}/action', {"action":"pause"})
        paused = self.wait_idle(game_id)
        self.assertFalse(paused["auto"])
        self.request(f'/api/games/{game_id}/action', {"action":"run"})
        for _ in range(300):
            game = self.request('/api/games/'+game_id)
            if game["winner"]:
                break
            time.sleep(.04)
        self.assertEqual(game["winner"], "good")
        full = self.request(f'/api/archives/{game_id}/export?perspective=god')
        self.assertEqual(full["snapshot"]["winner"], "good")
        early = self.request(f'/api/archives/{game_id}?cursor=0')
        self.assertIsNone(early["winner"])
        self.assertFalse(early["can_resume"])

    def test_error_status_and_cross_site_mutation(self):
        for path,data,status in [('/api/games',{"seed":-1},400),('/api/games',{"provider":"unknown"},400),('/api/games/missing/action',{"action":"step"},404)]:
            with self.subTest(path=path, data=data), self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(path,data)
            self.assertEqual(caught.exception.code,status)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/games',{}, {"Content-Type":"application/json","Sec-Fetch-Site":"cross-site"})
        self.assertEqual(caught.exception.code,403)

    def test_static_assets(self):
        for path in ('/', '/lab', '/app.js', '/common.js', '/theme.js', '/style.css', '/lab.js', '/lab.css', '/favicon.svg'):
            with self.subTest(path=path), urllib.request.urlopen(self.url+path) as response:
                self.assertEqual(response.status,200)
                self.assertTrue(response.read())
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])

    def test_static_allow_list_rejects_other_paths(self):
        for path in ('/../werewolf/server.py', '/%2e%2e/README.md', '/index.html', '/data/x.json'):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(self.url + path)
            self.assertEqual(caught.exception.code, 404)

    def test_pause_between_actions_does_not_start_another(self):
        gap_entered = threading.Event()
        gap_release = threading.Event()
        session = Session(Game(DemoAgent()), self.app.store)
        def controlled_gap(duration):
            gap_entered.set()
            gap_release.wait(3)
        with patch('werewolf.server.time.sleep', side_effect=controlled_gap):
            session.command('run')
            self.assertTrue(gap_entered.wait(3))
            self.assertEqual(len(session.game.state['audits']), 1)
            session.command('pause')
            gap_release.set()
            for _ in range(100):
                if not session.busy:
                    break
                threading.Event().wait(.01)
        self.assertFalse(session.busy)
        self.assertEqual(len(session.game.state['audits']), 1)


if __name__ == "__main__":
    unittest.main()
