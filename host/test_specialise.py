"""The specialiser, without a board: fetch from a folder into the model repos (copies), then Hermes learns a little
more on worlds like yours (Hyperion's exact maths here, --backend numpy), with before and after measured.

    python3 host/test_specialise.py        (skips if Hermes isn't next to this repo)
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import specialise as S  # noqa: E402

HERMES = S.model_dir('hermes')


@unittest.skipUnless(HERMES, 'Hermes isn\'t next to hyperion-hardware')
class Specialise(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.models = os.path.join(self.tmp, 'models')
        shutil.copytree(HERMES, os.path.join(self.models, 'Hermes'), ignore=shutil.ignore_patterns('.git', 'runs', '__pycache__'))
        S.LOG = os.path.join(self.tmp, 'specialised.json')
        # a "trained" pilot, as hyperion-model-training would upload it
        sys.path.insert(0, HERMES)
        from hermes.policy import Pilot
        from hermes.skills import sizes
        got = os.path.join(self.tmp, 'fetched', 'hermes')
        os.makedirs(got)
        Pilot(sizes('home'), seed=3).save(os.path.join(got, 'hermes-home.npz'), {'model': 'Hermes-Nyx'})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fetch_then_specialise_hermes(self):
        self.assertEqual(S.main(['--models', self.models, 'fetch', '--line', 'nyx', '--folder', os.path.join(self.tmp, 'fetched')]), 0)
        self.assertTrue(os.path.exists(os.path.join(self.models, 'Hermes', 'runs', 'hermes', 'hermes-home.npz')))
        like = os.path.join(self.tmp, 'my-home.json')
        with open(like, 'w') as f:
            json.dump({'mean_out': [-6, 2], 'tau': [10, 12]}, f)
        self.assertEqual(S.main(['--models', self.models, 'hermes', '--skill', 'home', '--like', like, '--generations', '2', '--quick',
                                 '--backend', 'numpy']), 0)
        self.assertTrue(os.path.exists(os.path.join(self.models, 'Hermes', 'runs', 'hermes', 'home.npz')))
        done = json.load(open(S.LOG))
        self.assertEqual([d['did'] for d in done], ['fetch', 'hermes'])
        self.assertIn('before', done[1])
        self.assertIn('after', done[1])
        self.assertEqual(S.main(['--models', self.models, 'status']), 0)

    def test_no_files_says_so(self):
        empty = os.path.join(self.tmp, 'empty')
        os.makedirs(empty)
        with self.assertRaises(SystemExit):
            S.main(['--models', self.models, 'fetch', '--folder', empty])


if __name__ == '__main__':
    unittest.main()
