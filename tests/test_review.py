import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from werewolf.agents import DemoAgent
from werewolf.engine import Game
from werewolf.provider import ModelError
from werewolf.review import (DEFAULT_COACH_TIMEOUT, DEFAULT_PLAYER_TIMEOUT, ReviewJob, ReviewManager,
                             Reviewer, coach_packet, load_review_policy, player_packet, validate_review)
from werewolf.server import Application, handler_for
from werewolf.storage import ArchiveStore, write_json


def archive():
    game = Game(DemoAgent(),42)
    while not game.state['winner']:
        game.step()
    return game.export('god')


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.archive = archive()
        self.store = ArchiveStore(self.directory,self.directory/'empty')
        write_json(self.archive,self.directory/(self.archive['id']+'.json'))

    def tearDown(self):
        self.temp.cleanup()

    def wait_job(self,job):
        for _ in range(200):
            if not job.busy:
                return job.view()
            threading.Event().wait(.01)
        self.fail('review job did not finish')

    def test_personal_reflections_only_receive_their_original_information(self):
        for actor in range(1,7):
            packet = player_packet(self.archive,actor)
            self.assertNotIn('players',packet)
            self.assertTrue(all(a['actor']==actor for a in packet['decisions']))
            allowed = {e['id'] for e in self.archive['snapshot']['events'] if e['audience'] is None or actor in e['audience']}
            self.assertEqual({e['id'] for e in packet['events']},allowed)
            packet['self']['name']='mutated'
            self.assertNotEqual(self.archive['snapshot']['players'][actor-1]['name'],'mutated')
        coach = coach_packet(self.archive,[])
        self.assertEqual(len(coach['players']),6)

    def test_unfinished_games_rejected_and_archive_never_modified(self):
        unfinished = Game(DemoAgent()).export('god')
        with self.assertRaises(ValueError):
            ReviewJob(unfinished,self.directory/'review.json')
        before = copy.deepcopy(self.archive)
        job = ReviewJob(self.archive,self.directory/'review.json')
        job.start('demo')
        result = self.wait_job(job)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['completed_steps'],7)
        self.assertEqual(len(result['players']),6)
        self.assertEqual(result['stats']['requests'],0)
        self.assertEqual(self.archive,before)
        self.assertIn('不是大模型',result['coach']['content']['summary'])

    def test_invented_or_private_event_reference_rejected(self):
        packet = player_packet(self.archive,1)
        answer = Reviewer('demo').complete(packet)
        for refs in ([999999],[True],[],['1']):
            invalid = copy.deepcopy(answer)
            invalid['key_moment']['event_ids'] = refs
            with self.subTest(refs=refs),self.assertRaises(ModelError):
                validate_review(invalid,packet)
        unavailable = next(e['id'] for e in self.archive['snapshot']['events'] if e['audience'] is not None and 1 not in e['audience'])
        answer['key_moment']['event_ids']=[unavailable]
        with self.assertRaises(ModelError):
            validate_review(answer,packet)

    def test_failed_stage_retries_without_regenerating_saved_players(self):
        original = Reviewer.complete
        calls = []
        def fail_third(reviewer,packet,coach=False):
            calls.append('coach' if coach else packet['self']['id'])
            if len(calls)==3:
                raise ModelError('temporary failure')
            return original(reviewer,packet,coach)
        job = ReviewJob(self.archive,self.directory/'review.json')
        with patch.object(Reviewer,'complete',fail_third):
            job.start('demo')
            first = self.wait_job(job)
            self.assertEqual(first['completed_steps'],2)
            self.assertEqual(first['status'],'error')
            restarted = ReviewJob(self.archive,job.path,json.loads(job.path.read_text()))
            restarted.start('demo')
            result = self.wait_job(restarted)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(calls,[1,2,3,3,4,5,6,'coach'])

    def test_concurrent_start_and_completed_cache_do_not_duplicate_calls(self):
        entered,release = threading.Event(),threading.Event()
        original = Reviewer.complete
        calls = []
        def blocked(reviewer,packet,coach=False):
            calls.append(1)
            if len(calls)==1:
                entered.set();release.wait(3)
            return original(reviewer,packet,coach)
        manager = ReviewManager(self.store)
        job = manager.get(self.archive['id'])
        with patch.object(Reviewer,'complete',blocked):
            job.start('demo')
            self.assertTrue(entered.wait(3))
            job.start('demo')
            release.set()
            self.assertEqual(self.wait_job(job)['status'],'completed')
            job.start('demo')
        self.assertEqual(len(calls),7)
        with patch.object(Reviewer,'complete',side_effect=AssertionError('cached result must not call model')):
            cached = ReviewManager(self.store).get(self.archive['id'])
            cached.start('demo')
            self.assertEqual(cached.view()['completed_steps'],7)

    def test_coach_packet_keeps_every_event_id_but_strips_duplicated_payloads(self):
        root = Path(__file__).resolve().parents[1]
        source = json.loads((root/'examples/minimax-max-immersive-seed42.json').read_text(encoding='utf-8'))
        saved = json.loads((root/'examples/reviews/255b768f0468.json').read_text(encoding='utf-8'))
        packet = coach_packet(source, saved['players'])
        snapshot = source['snapshot']
        self.assertEqual([e['id'] for e in packet['events']], [e['id'] for e in snapshot['events']])
        self.assertTrue(all('audience' not in e for e in packet['events']))
        self.assertTrue(all('ballots' not in e for e in packet['events'] if e['kind']=='vote_result'))
        self.assertTrue(all('claim' not in e for e in packet['events'] if e.get('claim')=='undisclosed'))
        self.assertTrue(all(set(d)=={'actor','day','phase','action','target','reason'} for d in packet['decisions']))
        self.assertTrue(all(set(p)=={'actor','name','role','summary','key_moment','lesson','next_time'}
                            for p in packet['player_reflections']))
        legacy = {'events':[{k:copy.deepcopy(v) for k,v in e.items() if k!='audience'} for e in snapshot['events']],
                  'player_reflections':[{k:copy.deepcopy(p[k]) for k in ('actor','name','role','content')} for p in saved['players']]}
        self.assertLess(len(json.dumps(packet['events'],ensure_ascii=False)), len(json.dumps(legacy['events'],ensure_ascii=False)))
        self.assertLessEqual(len(json.dumps(packet['player_reflections'],ensure_ascii=False)),
                             len(json.dumps(legacy['player_reflections'],ensure_ascii=False)))

    def test_review_policy_defaults_and_env_override_without_reducing_model_strength(self):
        with patch.dict(os.environ,{'WEREWOLF_REVIEW_PLAYER_TIMEOUT':'','WEREWOLF_COACH_TIMEOUT':''}):
            policy = load_review_policy()
            self.assertEqual(policy.player_timeout,DEFAULT_PLAYER_TIMEOUT)
            self.assertEqual(policy.coach_timeout,DEFAULT_COACH_TIMEOUT)
            self.assertGreater(policy.coach_timeout,policy.player_timeout)
        with patch.dict(os.environ,{'WEREWOLF_COACH_TIMEOUT':'2400','WEREWOLF_REVIEW_PLAYER_TIMEOUT':'900'}):
            policy = load_review_policy()
            self.assertEqual(policy.coach_timeout,2400)
            self.assertEqual(policy.player_timeout,900)
            described = policy.describe({'temperature':0.9,'max_tokens':32768,'reasoning_effort':'max'})
            self.assertEqual(described['coach']['timeout_source'],'env')
            self.assertEqual(described['coach']['parameters']['reasoning_effort'],'max')
            self.assertEqual(described['player']['parameters']['reasoning_effort'],'max')
        for name,value in (('WEREWOLF_COACH_TIMEOUT','0'),('WEREWOLF_COACH_TIMEOUT','abc'),('WEREWOLF_REVIEW_PLAYER_TIMEOUT','-1')):
            with self.subTest(name=name,value=value), patch.dict(os.environ,{name:value}):
                with self.assertRaises(ValueError):
                    load_review_policy()

    def test_coach_uses_real_player_reflections_and_preserves_max_metadata(self):
        calls = []
        class FakeProvider:
            def __init__(self,config):
                self.config=config;self.requests=0;self.tokens=0;self.elapsed=0;self.last_call={}
            def complete(self,system,packet,**kwargs):
                self.requests+=1
                calls.append({'coach':'self' not in packet,'timeout':kwargs.get('timeout')})
                self.last_call={'parameters':self.config.generation(),'usage':{'total_tokens':123},'seconds':.01}
                if 'self' not in packet:
                    self_test.assertEqual(len(packet['player_reflections']),6)
                    self_test.assertEqual(packet['player_reflections'][0]['actor'],1)
                    self_test.assertNotIn('generation',packet['player_reflections'][0])
                    self_test.assertTrue(all('speech' not in d and 'memory' not in d for d in packet['decisions']))
                self_test.assertEqual(self.config.timeout,600)
                return Reviewer('demo').complete(packet,'self' not in packet)
            def stats(self):
                return {'requests':self.requests,'tokens':self.requests * 123,'seconds':.07}
        from werewolf.provider import ProviderConfig
        self_test=self
        with (patch('werewolf.review.ProviderConfig.load',return_value=ProviderConfig('https://test.invalid','MiniMax-M3.1-Flash','fake-key')),
              patch('werewolf.review.ChatProvider',FakeProvider)):
            job = ReviewJob(self.archive,self.directory/'review.json')
            job.start('myai')
            result=self.wait_job(job)
        self.assertEqual(result['stats']['requests'],7)
        self.assertEqual(result['generation']['reasoning_effort'],'max')
        self.assertEqual(result['review_policy']['player']['timeout_seconds'],DEFAULT_PLAYER_TIMEOUT)
        self.assertEqual(result['review_policy']['coach']['timeout_seconds'],DEFAULT_COACH_TIMEOUT)
        self.assertTrue(all(p['generation']['parameters']['reasoning_effort']=='max' for p in result['players']))
        self.assertEqual(calls[-1],{'coach':True,'timeout':DEFAULT_COACH_TIMEOUT})
        self.assertTrue(all(c['timeout']==DEFAULT_PLAYER_TIMEOUT for c in calls[:-1]))
        self.assertNotIn('fake-key',json.dumps(result))

    def test_saved_error_review_without_policy_resumes_only_the_coach_stage(self):
        job = ReviewJob(self.archive,self.directory/'review.json')
        job.start('demo')
        completed = self.wait_job(job)
        saved = json.loads(job.path.read_text(encoding='utf-8'))
        saved.pop('review_policy',None)
        saved['status']='error'; saved['error']='old timeout'; saved['coach']=None
        self.assertEqual(len(saved['players']),6)
        saved_players = copy.deepcopy(saved['players'])
        resumed = ReviewJob(self.archive,job.path,saved)
        self.assertEqual(resumed.view()['completed_steps'],6)
        self.assertEqual(resumed.view()['status'],'error')
        calls=[]
        original = Reviewer.complete
        def counted(reviewer,packet,coach=False):
            calls.append('coach' if coach else packet['self']['id'])
            return original(reviewer,packet,coach)
        with patch.object(Reviewer,'complete',counted):
            resumed.start('demo')
            result = self.wait_job(resumed)
        self.assertEqual(calls,['coach'])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['players'],saved_players)
        self.assertIn('review_policy',result)
        self.assertIsNotNone(result['coach'])

    def test_bundled_real_six_of_seven_review_loads_without_a_model_call(self):
        root = Path(__file__).resolve().parents[1]
        source = json.loads((root/'examples/minimax-max-immersive-seed42.json').read_text(encoding='utf-8'))
        saved = json.loads((root/'examples/reviews/255b768f0468.json').read_text(encoding='utf-8'))
        job = ReviewJob(source,self.directory/'bundled.json',saved)
        view = job.view()
        self.assertEqual(view['schema_version'],1)
        self.assertEqual(view['completed_steps'],6)
        self.assertEqual(view['status'],'error')
        self.assertIsNone(view['coach'])
        self.assertEqual([p['actor'] for p in view['players']],list(range(1,7)))
        self.assertNotIn('fake-key',json.dumps(view))

    def test_http_endpoints_start_progress_export_and_finished_gate(self):
        app = Application(self.store)
        server = ThreadingHTTPServer(('127.0.0.1',0),handler_for(app))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f'http://127.0.0.1:{server.server_port}'
        def request(path,data=None):
            req=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=3) as response:
                return json.load(response)
        try:
            prefix=f'/api/archives/{self.archive["id"]}/review'
            self.assertEqual(request(prefix)['status'],'idle')
            request(prefix,{'provider':'demo'})
            result=self.wait_job(app.reviews.get(self.archive['id']))
            self.assertEqual(result['status'],'completed')
            self.assertEqual(request(prefix+'/export')['coach'],result['coach'])
            new=app.create({'provider':'demo'})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                request(f'/api/archives/{new.game.state["id"]}/review',{'provider':'demo'})
            self.assertEqual(caught.exception.code,400)
        finally:
            server.shutdown();server.server_close()


if __name__ == '__main__':
    unittest.main()
