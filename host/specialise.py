"""Hyperion as the specialiser: it takes a line's trained models and carries on training them, on the chip, with your
own data, so they fit your home, your town, your market or your idea of a good answer.

The big training happens on rented GPUs (hyperion-model-training). Then the models come home, and every multiply of
the rest of their learning is done by Hyperion on your board. Your data never leaves your desk.

    python3 host/specialise.py fetch --line nyx                  the line's trained files (your private Hugging Face repo;
                                                                 your token is used once and not kept), into each model's
                                                                 own folder, where it carries on from
    python3 host/specialise.py fetch --line nyx --folder DIR     ... or from a folder you downloaded yourself
    python3 host/specialise.py hermes --skill home --like my-home.json     Hermes's pilot, on homes like yours
    python3 host/specialise.py orion --places stops.csv --vans 3           Orion's dispatcher, on your town
    python3 host/specialise.py kepler --market prices.csv                  Kepler's trader, on your market
    python3 host/specialise.py phaethon                                    Phaethon's verifier, from your /good and /bad marks
    python3 host/specialise.py status                                      what's here, and what's been specialised

Add --backend fake to try it all without a board (the pretend board: the same commands, slower), or --backend numpy
for Hyperion's exact maths on this computer. Each model shows how it did on YOUR worlds before and after.

The models' repos (Kepler, Hermes, Orion, Phaethon) need to be next to this one (bash setup.sh in
hyperion-model-training gets them), or say where: --models DIR.
"""
import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HF_USER = os.environ.get('HF_USER', 'dpateldev7')
REPOS = {'primal': 'hyperion-models', 'nyx': 'hyperion-nyx', 'aegis': 'hyperion-aegis'}
NAMES = {'kepler': ('Kepler', 'kepler'), 'hermes': ('Hermes', 'hermes'), 'orion': ('Orion', 'orion'), 'phaethon': ('Phaethon', 'phaethon')}
WANT = ['kepler/*.npz', 'hermes/hermes-*.npz', 'hermes/hermes-*.npz.es.npz', 'orion/*.npz', 'phaethon/phaethon.hyp.npz',
        'phaethon/tokenizer.json', 'phaethon/verifier.npz']
LOG = os.path.join(os.path.expanduser('~'), '.hyperion', 'specialised.json')


def model_dir(name, models=None):
    """Where a model's repo is: --models, $HYPERION_<NAME>, or next to hyperion-hardware."""
    parent = models or os.environ.get('HYPERION_MODELS') or os.path.dirname(HERE)
    for folder in (os.environ.get('HYPERION_' + name.upper()), os.path.join(parent, NAMES[name][0]), os.path.join(parent, NAMES[name][1])):
        if folder and os.path.isdir(os.path.join(folder, NAMES[name][1])):
            return folder
    return None


def log(entry):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    try:
        with open(LOG) as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = []
    got.append(dict(entry, at=time.strftime('%Y-%m-%d %H:%M')))
    with open(LOG, 'w') as f:
        json.dump(got[-200:], f, indent=1)


def say(text):
    print(text, flush=True)


# ── fetching a line's trained models ─────────────────────────────────────────────────────────────────────────────────
def fetch(a):
    src = a.folder
    if not src:
        try:
            from huggingface_hub import snapshot_download
        except ImportError:
            raise SystemExit('pip3 install huggingface_hub (or download the files yourself and use --folder).')
        token = os.environ.get('HF_TOKEN') or getpass.getpass('A Hugging Face "Read" token (huggingface.co > Settings > Access Tokens; '
                                                              'used once, not kept): ').strip()
        src = os.path.join(os.path.expanduser('~'), '.hyperion', 'fetched', a.line)
        repo = '%s/%s' % (HF_USER, REPOS[a.line])
        say('Getting %s (only the files the chip can carry on from)...' % repo)
        snapshot_download(repo_id=repo, local_dir=src, allow_patterns=WANT, token=token or None, **({'revision': a.version} if a.version else {}))
    placed, missing = [], []
    for name in NAMES:
        got = os.path.join(src, name)
        if not os.path.isdir(got):
            continue
        repo = model_dir(name, a.models)
        if not repo:
            missing.append(NAMES[name][0])
            continue
        dest = os.path.join(repo, 'runs', name)
        os.makedirs(dest, exist_ok=True)
        for f in sorted(os.listdir(got)):
            if f.endswith(('.npz', '.json')):
                shutil.copy2(os.path.join(got, f), os.path.join(dest, f))
                placed.append('%s/runs/%s/%s' % (os.path.basename(repo), name, f))
    for p in placed:
        say('  ' + p)
    if missing:
        say('Not next to this repo, so skipped: %s (bash setup.sh in hyperion-model-training gets them, or --models DIR).' % ', '.join(missing))
    if not placed:
        raise SystemExit('Nothing was there to place: is %s the right line, and is it trained?' % a.line)
    log({'did': 'fetch', 'line': a.line, 'files': len(placed)})
    say('Ready: each model carries on from these. Now, for example: python3 host/specialise.py hermes --skill home --like my-home.json')
    return 0


# ── running one model's own learning, on the chip ──────────────────────────────────────────────────────────────────
def run_in(name, args, a):
    repo = model_dir(name, a.models)
    if not repo:
        raise SystemExit('%s isn\'t next to this repo (bash setup.sh in hyperion-model-training gets it, or --models DIR).' % NAMES[name][0])
    cmd = [sys.executable, '-u'] + args + ['--backend', a.backend]
    if a.backend == 'board' and a.port:
        cmd += ['--port', a.port]
    say('+ (in %s) %s' % (os.path.basename(repo), ' '.join(cmd[2:])))
    t0 = time.time()
    code = subprocess.call(cmd, cwd=repo)
    if code:
        raise SystemExit('%s stopped (%d). If it couldn\'t find the board: plug it in, or add --backend fake to try without one.' % (NAMES[name][0], code))
    return repo, time.time() - t0


def hermes_score(repo, skill, like, n=128):
    """A pilot's mean score on worlds like yours (the same check Hermes's training uses), with Hyperion's maths."""
    sys.path.insert(0, repo)
    import hyperion_engine
    from hermes import skills
    from hermes.policy import Pilot
    skills.set_like(like)
    out = {}
    for label, path in (('saved', os.path.join(repo, 'runs', 'hermes', skill + '.npz')), ('fetched', os.path.join(repo, 'runs', 'hermes', 'hermes-%s.npz' % skill))):
        if os.path.exists(path):
            pilot, _ = Pilot.load(path)
            eng = hyperion_engine.Engine('numpy')
            env = skills.run(skill, lambda obs, env: pilot.act(eng, obs), n=n, seed=10 ** 6)
            out[label] = float(env.result().mean())
    rule = skills.run(skill, skills.SKILLS[skill].rule, n=n, seed=10 ** 6)
    out['rule'] = float(rule.result().mean())
    return out


def hermes(a):
    repo = model_dir('hermes', a.models)
    if not repo:
        raise SystemExit('Hermes isn\'t next to this repo (bash setup.sh in hyperion-model-training gets it, or --models DIR).')
    like = json.load(open(a.like)) if a.like else {}
    before = hermes_score(repo, a.skill, like)
    start = before.get('saved', before.get('fetched'))
    if start is None:
        raise SystemExit('No trained Hermes %s pilot yet: python3 host/specialise.py fetch --line nyx' % a.skill)
    say('On worlds like yours: the pilot scores %.1f, the ordinary rule %.1f. Now learning on the chip...' % (start, before['rule']))
    args = ['train.py', '--skill', a.skill, '--resume', '--generations', str(a.generations)]
    if a.like:
        args += ['--like', os.path.abspath(a.like)]
    if a.quick:
        args += ['--pairs', '2', '--worlds', '2']
    _, secs = run_in('hermes', args, a)
    after = hermes_score(repo, a.skill, like).get('saved', start)
    say('\nHermes, %s, on worlds like yours: %.1f before, %.1f now (the ordinary rule: %.1f), after %.0f minutes on %s.'
        % (a.skill, start, after, before['rule'], secs / 60, a.backend))
    log({'did': 'hermes', 'skill': a.skill, 'like': a.like, 'before': start, 'after': after, 'rule': before['rule'], 'backend': a.backend})
    return 0


def orion(a):
    args = ['train.py', '--resume', '--generations', str(a.generations)]
    if a.places:
        args += ['--places', os.path.abspath(a.places), '--vans', str(a.vans)] + (['--van-holds', str(a.van_holds)] if a.van_holds else [])
    if a.crew:
        args += ['--kind', 'crew']
    _, secs = run_in('orion', args, a)
    log({'did': 'orion', 'places': a.places, 'crew': a.crew, 'backend': a.backend, 'minutes': round(secs / 60, 1)})
    say('Orion carried on from where it was, on %s. Its plans on your town now: python3 plan.py deliveries %s (in Orion).'
        % (a.backend, a.places or 'your-stops.csv'))
    return 0


def kepler(a):
    market = os.path.abspath(a.market)
    run_in('kepler', ['trade.py', 'learn', market, '--generations', str(a.generations)], a)
    repo = model_dir('kepler', a.models)
    say('\nHow it did on the days of your market it never learned from:')
    subprocess.call([sys.executable, '-u', 'trade.py', 'test', market], cwd=repo)
    log({'did': 'kepler', 'market': a.market, 'backend': a.backend})
    return 0


def phaethon(a):
    _, secs = run_in('phaethon', ['specialize.py', '--steps', str(a.steps)], a)
    log({'did': 'phaethon', 'backend': a.backend, 'minutes': round(secs / 60, 1)})
    say('Phaethon\'s verifier now leans towards what you marked good. ask.py uses it straight away.')
    return 0


def status(a):
    say('The models next to this repo:')
    for name in NAMES:
        repo = model_dir(name, a.models)
        runs = os.path.join(repo, 'runs', name) if repo else None
        files = sorted(os.listdir(runs)) if runs and os.path.isdir(runs) else []
        say('  %-9s %s' % (NAMES[name][0], (', '.join(files[:8]) + (' ...' if len(files) > 8 else '')) if files else ('(no trained files yet)' if repo else '(not here)')))
    try:
        with open(LOG) as f:
            done = json.load(f)
    except (OSError, ValueError):
        done = []
    if done:
        say('\nSpecialised:')
        for d in done[-12:]:
            extra = ' (%.1f -> %.1f)' % (d['before'], d['after']) if 'before' in d else ''
            say('  %s  %s%s' % (d['at'], ' '.join('%s=%s' % (k, v) for k, v in d.items() if k not in ('at', 'before', 'after', 'rule') and v)[:120], extra))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--models', help='the folder the model repos are in (default: next to this one)')
    sub = ap.add_subparsers(dest='do', required=True)

    def chip(p):
        p.add_argument('--backend', choices=('board', 'fake', 'numpy'), default='board', help='board (the real one), fake, or numpy')
        p.add_argument('--port', help='the board\'s serial port (found by itself if not given)')
        return p
    p = sub.add_parser('fetch')
    p.add_argument('--line', choices=sorted(REPOS), default='nyx')
    p.add_argument('--folder', help='a folder with the files already (kepler/, hermes/, orion/, phaethon/)')
    p.add_argument('--version', help='an approved version\'s branch (Aegis), instead of the first files')
    p = chip(sub.add_parser('hermes'))
    p.add_argument('--skill', default='home')
    p.add_argument('--like', help='a JSON of your world (Hermes\'s examples/my-home.json shows how)')
    p.add_argument('--generations', type=int, default=150)
    p.add_argument('--quick', action='store_true', help=argparse.SUPPRESS)
    p = chip(sub.add_parser('orion'))
    p.add_argument('--places', help='your deliveries CSV (like Orion\'s plan.py deliveries takes)')
    p.add_argument('--vans', type=int, default=2)
    p.add_argument('--van-holds', type=int)
    p.add_argument('--crew', action='store_true', help='the crews\' planner instead of the routes')
    p.add_argument('--generations', type=int, default=100)
    p = chip(sub.add_parser('kepler'))
    p.add_argument('--market', required=True, help='your market\'s prices: date,close')
    p.add_argument('--generations', type=int, default=150)
    p = chip(sub.add_parser('phaethon'))
    p.add_argument('--steps', type=int, default=200)
    sub.add_parser('status')
    a = ap.parse_args(argv)
    return {'fetch': fetch, 'hermes': hermes, 'orion': orion, 'kepler': kepler, 'phaethon': phaethon, 'status': status}[a.do](a)


if __name__ == '__main__':
    sys.exit(main())
