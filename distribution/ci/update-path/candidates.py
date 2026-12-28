#!/usr/bin/env python3
"""The package candidates of the update-path run: pull request merge commits, resolved once (Python stdlib + git).

  resolve [--out F] [--github-output F]
      git ls-remote + fetch of each candidate's refs/pull/<n>/merge: its commit, tree, parents (base, pull request
      head), the pull request head and the base branch head now, and the git object of every product path. Prints
      the JSON (and writes it to --out); --github-output appends <name>_sha, <name>_tree, <name>_parents and
      <name>_ref for the jobs that test the candidates, so that every sample tests the same commits even when a merge
      ref moves on.
      Once a pull request is merged, GitHub drops its merge ref: the candidate is then the base branch head, which
      holds the pull request head ("state": "merged"). A pull request without a merge ref that is not merged either
      (closed, or in conflict with its base) is an error.
  compare --tested F [--json OUT]
      resolve the candidates again (now: the merge ref, or the base branch head of a merged pull request) and compare
      their product paths with the tested ones. Exit 0 when the product paths of both candidates are identical, 1
      otherwise. The product paths are what a package install runs or installs: scripts/, quadlet/, systemd/,
      config/ and the Containerfile (a path a repository does not have counts as identical when it is missing on both
      sides).

Public repositories only; nothing is executed from them.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

CANDIDATES = (
    # name, repository, pull request, base branch
    ('emqx', 'https://github.com/WOOWTECH/Woow_podman_emqx.git', 24, 'main'),
    ('nextcloud', 'https://github.com/WOOWTECH/Woow_podman_nextcloud.git', 17, 'maint/image-v1'),
)
PRODUCT_PATHS = ('scripts', 'quadlet', 'systemd', 'config', 'Containerfile')


def git(*args, cwd=None):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def ls_remote(repo, refs):
    out = git('ls-remote', repo, *refs)
    found = {}
    for line in out.splitlines():
        sha, _, ref = line.partition('\t')
        found[ref] = sha
    return found


def object_of(cwd, commit, path):
    proc = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', f'{commit}:{path}'], cwd=cwd,
                          capture_output=True, text=True)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def is_ancestor(cwd, older, newer):
    return subprocess.run(['git', 'merge-base', '--is-ancestor', older, newer], cwd=cwd,
                          capture_output=True).returncode == 0


def resolve_one(name, repo, pr, base, workdir):
    merge_ref, head_ref, base_ref = f'refs/pull/{pr}/merge', f'refs/pull/{pr}/head', f'refs/heads/{base}'
    remote = ls_remote(repo, [merge_ref, head_ref, base_ref])
    cwd = os.path.join(workdir, name)
    git('clone', '--quiet', '--bare', '--filter=blob:none', '--no-tags', repo, cwd)
    if merge_ref in remote:
        state, ref = 'open', merge_ref
    elif head_ref in remote and base_ref in remote:
        # no merge ref: merged (the base branch holds the pull request head), closed or in conflict
        git('fetch', '--quiet', 'origin', f'+{head_ref}:refs/pr-head', f'+{base_ref}:refs/pr-base', cwd=cwd)
        if not is_ancestor(cwd, 'refs/pr-head', 'refs/pr-base'):
            raise SystemExit(f'{name}: {repo} has no {merge_ref}, and {base} does not hold the head of pull request '
                             f'#{pr} (closed without a merge, or in conflict with {base})')
        state, ref = 'merged', base_ref
    else:
        raise SystemExit(f'{name}: {repo} has neither {merge_ref} nor {head_ref} and {base_ref}')
    git('fetch', '--quiet', 'origin', f'+{ref}:refs/candidate', cwd=cwd)
    sha = git('rev-parse', 'refs/candidate', cwd=cwd)  # what was fetched (a ref can move after ls-remote)
    tree = git('rev-parse', f'{sha}^{{tree}}', cwd=cwd)
    parents = git('rev-list', '--parents', '-n', '1', sha, cwd=cwd).split()[1:]
    return {'name': name, 'repo': repo, 'pull_request': pr, 'state': state, 'ref': ref, 'sha': sha, 'tree': tree,
            'parents': parents, 'pr_head_now': remote.get(head_ref), 'base_branch': base,
            'base_head_now': remote.get(base_ref),
            'product_paths': {path: object_of(cwd, sha, path) for path in PRODUCT_PATHS}}


def resolve_all():
    with tempfile.TemporaryDirectory(prefix='candidates.') as workdir:
        return {name: resolve_one(name, repo, pr, base, workdir) for name, repo, pr, base in CANDIDATES}


def compare(tested, now):
    report = {'ok': True, 'candidates': {}}
    for name, entry in tested.items():
        current = now.get(name, {})
        paths = {}
        for path in PRODUCT_PATHS:
            a = entry.get('product_paths', {}).get(path)
            b = current.get('product_paths', {}).get(path)
            paths[path] = {'tested': a, 'now': b, 'identical': a == b}
        same = all(p['identical'] for p in paths.values())
        report['candidates'][name] = {'tested_sha': entry.get('sha'), 'tested_tree': entry.get('tree'),
                                      'now_state': current.get('state'), 'now_ref': current.get('ref'),
                                      'now_sha': current.get('sha'), 'now_tree': current.get('tree'),
                                      'same_tree': entry.get('tree') == current.get('tree'),
                                      'now_pr_head': current.get('pr_head_now'),
                                      'now_base_head': current.get('base_head_now'),
                                      'same_commit': entry.get('sha') == current.get('sha'),
                                      'product_paths_identical': same, 'paths': paths}
        report['ok'] = report['ok'] and same
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('resolve')
    p.add_argument('--out')
    p.add_argument('--github-output')
    p = sub.add_parser('compare')
    p.add_argument('--tested', required=True)
    p.add_argument('--json')
    args = parser.parse_args(argv)
    if args.command == 'resolve':
        data = resolve_all()
        text = json.dumps(data, indent=1, sort_keys=True)
        if args.out:
            with open(args.out, 'w', encoding='utf-8') as out:
                out.write(text + '\n')
        if args.github_output:
            with open(args.github_output, 'a', encoding='utf-8') as out:
                for name, entry in data.items():
                    out.write(f'{name}_sha={entry["sha"]}\n{name}_tree={entry["tree"]}\n'
                              f'{name}_parents={" ".join(entry["parents"])}\n{name}_ref={entry["ref"]}\n')
        print(text)
        return 0
    with open(args.tested, encoding='utf-8') as handle:
        tested = json.load(handle)
    report = compare(tested, resolve_all())
    text = json.dumps(report, indent=1, sort_keys=True)
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as out:
            out.write(text + '\n')
    print(text)
    for name, entry in report['candidates'].items():
        print(f'{name}: tested {entry["tested_sha"][:12]} (tree {entry["tested_tree"][:12]}); now '
              f'{entry["now_state"] or "unresolved"} {entry["now_ref"] or ""} {(entry["now_sha"] or "none")[:12]} '
              f'(tree {(entry["now_tree"] or "none")[:12]}{", the same tree" if entry["same_tree"] else ""}): '
              f'product paths {"identical" if entry["product_paths_identical"] else "DIFFERENT"}')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
