"""Regression tests for startup-adjacent API and replay/data failures."""
import bz2
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import app
import midlane as m


def event(t, typ, **kw):
    return dict(t=t, type=typ, a='npc_dota_hero_a', src='', tg='npc_dota_hero_b',
                inf='', v=0, ah=True, th=True, ai=False, ti=False, dt='physical', **kw)


HEROES = {1: {'npc': 'npc_dota_hero_a', 'cn': 'A'}, 2: {'npc': 'npc_dota_hero_b', 'cn': 'B'}}
PLAYERS = [{'hero_id': 1, 'player_slot': 0, 'lane_role': 2}, {'hero_id': 2, 'player_slot': 128, 'lane_role': 2}]
MATCH = {'players': PLAYERS, 'duration': 1800}


class Regressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        for key in ('CACHE', 'REPLAY', 'REPORTS'):
            p = patch.object(m, key, self.temp.name)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.temp.cleanup)

    def write(self, name, data):
        path = os.path.join(self.temp.name, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def analyze(self, events):
        return m.analyze(MATCH, HEROES, PLAYERS, {'events': events}, 6)

    def test_minute_boundary_and_fractional_time(self):
        a, b = event(59.5, 'DAMAGE'), event(360, 'DAMAGE')
        a['v'] = b['v'] = 50
        result = self.analyze([a, b])
        self.assertEqual(result['per_min']['A'], [1, 0, 0, 0, 0, 0])
        self.assertEqual(sum(x['hits'] for x in result['aa'].values()), 1)

    def test_illusions_not_counted_as_hero_hits_or_deaths(self):
        target, source, death = event(5, 'DAMAGE'), event(6, 'DAMAGE'), event(7, 'DEATH')
        target['ti'] = source['ai'] = death['ti'] = True
        result = self.analyze([target, source, death])
        self.assertFalse(result['aa'])
        self.assertFalse(result['skill'])
        self.assertFalse(result['kills'])

    def test_recovery_looks_past_report_boundary_and_includes_bottle(self):
        add, remove, damage = event(359, 'MODIFIER_ADD'), event(361, 'MODIFIER_REMOVE'), event(361, 'DAMAGE')
        add.update(inf='modifier_bottle_regeneration', duration=3)
        remove.update(inf=add['inf'], elapsed=2)
        damage['v'] = 50
        result = self.analyze([add, remove, damage])['regen'][0]
        self.assertEqual(result['hero'], 'B')
        self.assertTrue(result['interrupted'])
        self.assertEqual(result['item'], 'item_bottle')

    def test_missing_removal_never_claims_complete(self):
        add = event(359, 'MODIFIER_ADD')
        add.update(inf='modifier_clarity_potion', duration=25)
        self.assertEqual(self.analyze([add])['regen'][0]['status'], 'unknown')

    def test_early_removal_without_damage_is_not_claimed_as_damage(self):
        add, remove = event(100, 'MODIFIER_ADD'), event(105, 'MODIFIER_REMOVE')
        add.update(inf='modifier_flask_healing', duration=13)
        remove.update(inf=add['inf'], elapsed=5)
        r = self.analyze([add, remove])['regen'][0]
        self.assertEqual(r['status'], 'ended_early')
        self.assertFalse(r['interrupted'])

    def test_full_recovery_uses_replay_duration(self):
        add, remove = event(100, 'MODIFIER_ADD'), event(107, 'MODIFIER_REMOVE')
        add.update(inf='modifier_flask_healing', duration=7)
        remove.update(inf=add['inf'], elapsed=7)
        self.assertEqual(self.analyze([add, remove])['regen'][0]['status'], 'complete')

    def test_short_cache_not_used_for_long_or_full_parse(self):
        data = {'schema': m.EVENT_SCHEMA, 'complete': False, 'parsed_until': 420, 'events': []}
        self.write('events_123456.json', json.dumps(data).encode())
        self.assertIsNotNone(m.cached_events(123456, 360, True))
        self.assertIsNone(m.cached_events(123456, 600, True))
        self.assertIsNone(m.cached_events(123456, 360, False))

    def test_old_or_corrupt_cache_rejected(self):
        for content in (b'{', b'{"events": []}'):
            self.write('events_123456.json', content)
            self.assertIsNone(m.cached_events(123456, 360, True))

    def test_corrupt_metadata_cache_is_refetched(self):
        self.write('match_123456.json', b'{')
        with patch.object(m, 'http_json', return_value=MATCH) as fetch:
            self.assertEqual(m.match_data(123456), MATCH)
            fetch.assert_called_once()

    def test_local_dem_does_not_require_replay_url(self):
        path = self.write('123456.dem', b'PBDEMS2\0' + b'0' * 32)
        self.assertEqual(m.ensure_dem(123456, None), path)

    def test_bzip2_and_zstd_replays(self):
        import zstandard
        raw = b'PBDEMS2\0' + b'0' * 32
        for mid, data in ((123456, bz2.compress(raw)), (123457, zstandard.ZstdCompressor().compress(raw))):
            self.write(f'{mid}.dem.bz2', data)
            with open(m.ensure_dem(mid, None), 'rb') as f:
                self.assertEqual(f.read(), raw)

    def test_partial_zstd_not_reused_as_dem(self):
        import zstandard
        self.write('123456.dem.bz2', zstandard.ZstdCompressor().compress(b'PBDEMS2\0' + b'x' * 4096)[:-2])
        with self.assertRaises(RuntimeError):
            m.ensure_dem(123456, None)
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, '123456.dem')))
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, '123456.dem.part')))

    def test_same_team_override_rejected(self):
        with self.assertRaises(ValueError):
            m.detect_mids(MATCH, HEROES, 'a,a')

    def test_legacy_systemexit_becomes_failed_job(self):
        job = app.Job(123456, 6, True, False)
        app.CURRENT['id'] = job.id
        with patch.object(m, 'run', side_effect=SystemExit('expected failure')):
            app.run_job(job)
        self.assertEqual(job.status, 'error')
        self.assertIsNone(app.CURRENT['id'])

    def test_cached_report_can_run_without_replay_or_network(self):
        self.write('match_123456.json', json.dumps(MATCH).encode())
        self.write('events_123456.json', json.dumps({'schema': m.EVENT_SCHEMA, 'complete': True, 'events': []}).encode())
        with patch.object(m, 'heroes_table', return_value=HEROES), patch.object(m, 'http_json', side_effect=AssertionError('network')), patch.object(m, 'ensure_dem', side_effect=AssertionError('download')):
            result = m.run(123456, 6, True)
        self.assertTrue(os.path.isfile(result['json_path']))

    def test_http_invalid_json_and_minutes_return_400(self):
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/api/analyze'
            for raw in (b'[]', b'{', b'{"match_id":123456,"minutes":"oops"}', b'{"match_id":123456.5}', b'{"match_id":123456,"fast":"false"}'):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(url, data=raw, headers={'Content-Type': 'application/json'}))
                self.assertEqual(cm.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
