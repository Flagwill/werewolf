import copy
import json
from pathlib import Path
import tempfile
import unittest

from werewolf.agents import DemoAgent, validate_decision, system_prompt
from werewolf.engine import Game
from werewolf.provider import ModelError
from werewolf.server import Application
from werewolf.storage import ArchiveStore, ROOT, replay


class MemoryAgent(DemoAgent):
    def decide(self, observation):
        value = super().decide(observation)
        value['memory'] = f'private-for-seat-{observation["self"]["id"]}'
        return value


class ImmersiveTests(unittest.TestCase):
    def test_default_two_rounds_and_reversed_order(self):
        game = Game(DemoAgent())
        self.assertEqual(game.state['schema_version'], 2)
        self.assertEqual(game.state['discussion_rounds'], 2)
        while game.state['phase'] == 'night':
            game.step()
        first = game.state['queue'].copy()
        self.assertCountEqual(first, game.alive())
        for _ in first:
            game.step()
        self.assertEqual(game.state['round'], 2)
        self.assertEqual(game.state['queue'], list(reversed(first)))

    def test_questions_and_claims_are_public_but_memory_is_private(self):
        game = Game(MemoryAgent())
        while game.state['phase'] == 'night':
            game.step()
        speaker, _ = game.action()
        game.step()
        speech = next(e for e in reversed(game.state['events']) if e['kind'] == 'speech')
        target = speech['question_to']
        self.assertIn(speaker, game.alive())
        observation = game.observation(target)
        self.assertEqual(observation['interaction']['questions_for_you'][-1]['actor'], speaker)
        self.assertEqual(observation['interaction']['questions_for_you'][-1]['question'], speech['question'])
        own = game.observation(speaker)
        self.assertEqual(own['private']['memory'], f'private-for-seat-{speaker}')
        self.assertNotIn(f'private-for-seat-{speaker}', json.dumps(observation, ensure_ascii=False))
        self.assertNotIn('private-for-seat-', json.dumps(game.view('public')))
        self.assertFalse(any('role' in p for p in game.view()['players']))
        self.assertIn('普通村民逼成必须提供不存在的查验', system_prompt(own))

    def test_invalid_interaction_is_rejected_without_advancing(self):
        game = Game(DemoAgent())
        while game.state['phase'] == 'night':
            game.step()
        actor, _ = game.action()
        observation = game.observation(actor)
        for extra in ({'claim':'certified-seer'}, {'stance':actor}, {'question_to':7,'question':'为什么'}, {'question_to':None,'question':'没有目标'}, {'question_to':True,'question':'为什么'}):
            with self.subTest(extra=extra), self.assertRaises(ModelError):
                validate_decision({'speech':'我有具体判断',**extra}, observation)

    def test_tied_candidates_defend_before_revote(self):
        game = Game(DemoAgent(), 42)
        while game.state['phase'] != 'vote':
            game.step()
        class TieAgent(DemoAgent):
            def decide(self, obs):
                if obs['action'] == 'vote':
                    return {'target':{2:3,3:2,4:2,5:3,6:4}[obs['self']['id']]}
                return super().decide(obs)
        game.agent = TieAgent()
        for _ in game.alive():
            game.step()
        self.assertEqual(game.state['phase'], 'defense')
        self.assertEqual(game.state['queue'], [2,3])
        self.assertEqual(game.action(), (2,'speak'))
        self.assertEqual(game.observation(2)['legal_targets'], [])
        for _ in range(2):
            game.step()
        self.assertEqual(game.state['phase'], 'vote')
        self.assertEqual(game.legal_targets(2,'vote'), [3])
        defenses = [e for e in game.view()['events'] if e['kind']=='speech' and e['phase']=='defense']
        self.assertEqual([e['actor'] for e in defenses], [2,3])

    def test_new_and_legacy_archives_replay_exactly(self):
        for path in (ROOT/'examples').glob('*.json'):
            archive = json.loads(path.read_text())
            self.assertEqual(replay(archive).state, archive['snapshot'], path.name)
        game = Game(MemoryAgent(), 18)
        while not game.state['winner']:
            game.step()
        archive = game.export('god')
        self.assertEqual(replay(archive).state, game.state)
        for cursor in (0, 3, 8):
            view = replay(archive,cursor).view()
            self.assertEqual(view['decisions'],cursor)
            self.assertNotIn('private-for-seat-', json.dumps(view))

    def test_call_metadata_preserved_in_both_rulesets(self):
        class InstrumentedAgent(DemoAgent):
            def generation(self):
                return {'reasoning_effort':'max','max_tokens':32768,'temperature':0.9}
            def call_metadata(self):
                return {'parameters':self.generation(),'usage':{'total_tokens':123},'seconds':1.5}
        for ruleset in ('classic','immersive'):
            game = Game(InstrumentedAgent(),ruleset=ruleset)
            game.step()
            archive = game.export('god')
            self.assertEqual(archive['generation']['reasoning_effort'],'max')
            self.assertEqual(archive['audits'][0]['generation']['usage']['total_tokens'],123)
            self.assertEqual(replay(archive).state,game.state)
            self.assertEqual(game.view()['audits'],[])

    def test_forty_immersive_games_complete_legally(self):
        outcomes = set()
        for seed in range(40):
            game = Game(DemoAgent(),seed)
            for _ in range(200):
                if game.state['winner']:
                    break
                actor, _ = game.action()
                self.assertIn(actor,game.alive())
                game.step()
            self.assertIsNotNone(game.state['winner'])
            self.assertLessEqual(game.state['day'],8)
            outcomes.add(game.state['winner'])
            for a in game.state['audits']:
                if a['action'] != 'speak':
                    self.assertIn(a['target'],a['observation']['legal_targets'])
        self.assertTrue({'wolf','good'} <= outcomes)

    def test_archive_resume_after_server_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArchiveStore(Path(directory),Path(directory)/'empty')
            original = Application(store)
            session = original.create({'provider':'demo','seed':42})
            session.game.step()
            store.save(session.game)
            before = copy.deepcopy(session.game.state)
            restarted = Application(store)
            resumed = restarted.resume(before['id'])
            self.assertEqual(resumed.game.state,before)
            self.assertFalse(resumed.busy)
            self.assertIs(restarted.resume(before['id']),resumed)
            resumed.game.step()
            self.assertEqual(len(resumed.game.state['audits']),2)
            while not resumed.game.state['winner']:
                resumed.game.step()
            store.save(resumed.game)
            with self.assertRaises(ValueError):
                Application(store).resume(before['id'])


if __name__ == '__main__':
    unittest.main()
