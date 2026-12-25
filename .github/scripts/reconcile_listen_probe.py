"""Reconcile the live Listen probe handlers with the chart render before an upgrade.

Helm deletes a field only when the previous *release manifest* carried it and the
new manifest does not. A probe handler written to the live Deployment outside the
release (a `kubectl rollout undo`, a manual edit, a restored cluster) is therefore
never removed, and the next upgrade that renders a different handler is rejected
by the API server for the whole object:

    spec.template.spec.containers[0].readinessProbe.tcpSocket: Forbidden:
    may not specify more than 1 handler type

Every retry fails the same way, so the release stays stuck and main stays red
until someone reconciles the live object by hand (2026-12-17, dev
`readinessProbe` tcpSocket left on the Deployment after the drain change).
This step reconciles the probe handlers from this run's chart render, so the
upgrade applies the handler set the chart declares.

Only a probe whose handler set differs is touched, and all of its operations are
sent as one atomic patch, because removing the last handler on its own is invalid.
"""
import json
import subprocess
import sys

HANDLERS = ('exec', 'httpGet', 'tcpSocket', 'grpc')
PROBES = ('readinessProbe', 'livenessProbe', 'startupProbe')

# `helm template` takes the render flags but not the upgrade lifecycle flags.
DROP_FLAGS = {
    '--install', '--atomic', '--wait', '--wait-for-jobs', '--reuse-values',
    '--reset-values', '--force', '--force-replace', '--force-conflicts',
    '--take-ownership', '--cleanup-on-fail', '--devel', '--dry-run',
    '--server-side', '--hide-notes',
}
DROP_VALUE_FLAGS = {
    '--timeout', '--history-max', '--description', '--post-renderer',
    '--post-renderer-args', '--dry-run', '--server-side', '--output', '-o',
}


class Refused(Exception):
    """Only a fixed code may leave this module."""


def require(ok, code):
    if not ok:
        raise Refused(code)


def handlers(probe):
    if not isinstance(probe, dict):
        return frozenset()
    return frozenset(name for name in HANDLERS if probe.get(name) is not None)


def template_argv(argv):
    """Turn the deploy's `helm upgrade --install RELEASE CHART ...` into `helm template`."""
    require(len(argv) > 0 and argv[0] == 'helm', 'argv_invalid')
    rest = argv[1:]
    require('upgrade' in rest, 'argv_invalid')
    cut = rest.index('upgrade')
    prefix, tail = rest[:cut], rest[cut + 1:]
    out = ['helm', *prefix, 'template']
    positional = []
    i = 0
    while i < len(tail):
        token = tail[i]
        name = token.split('=', 1)[0]
        if name in DROP_FLAGS:
            i += 1
            continue
        if name in DROP_VALUE_FLAGS:
            i += 1 if '=' in token else 2
            continue
        if token.startswith('-'):
            out.append(token)
            if '=' not in token:
                require(i + 1 < len(tail), 'argv_invalid')
                out.append(tail[i + 1])
                i += 2
                continue
            i += 1
            continue
        positional.append(token)
        i += 1
    require(len(positional) >= 2, 'argv_invalid')
    release, chart = positional[0], positional[1]
    return out + [release, chart], release, chart


def namespace_of(argv):
    for index, token in enumerate(argv[:-1]):
        if token in ('-n', '--namespace'):
            return argv[index + 1]
        if token.startswith('--namespace='):
            return token.split('=', 1)[1]
    raise Refused('namespace_missing')


def run(args):
    return subprocess.run(args, capture_output=True, text=True)


def load_documents(rendered):
    import yaml

    return [doc for doc in yaml.safe_load_all(rendered) if isinstance(doc, dict)]


def rendered_deployment(documents, release):
    for doc in documents:
        if doc.get('kind') == 'Deployment' and (doc.get('metadata') or {}).get('name') == release:
            return doc
    raise Refused('render_missing_deployment')


def live_deployment(namespace, release):
    """The live Deployment JSON, or None when the release is not installed yet."""
    proc = run(['kubectl', '-n', namespace, 'get', 'deployment', release, '-o', 'json'])
    if proc.returncode != 0:
        if 'NotFound' in (proc.stderr or ''):
            return None
        raise Refused('live_read_failed')
    return json.loads(proc.stdout)


def container_index(live, container):
    containers = live['spec']['template']['spec']['containers']
    for index, item in enumerate(containers):
        if item.get('name') == container.get('name'):
            return index
    raise Refused('container_missing')


def plan(live, index, want, have):
    """One atomic patch body for every probe whose handler set differs."""
    operations, changes = [], []
    for probe in PROBES:
        wanted, current = want.get(probe), have.get(probe)
        if handlers(wanted) == handlers(current):
            continue
        path = f'/spec/template/spec/containers/{index}/{probe}'
        if wanted is None:
            operations.append({'op': 'remove', 'path': path})
        elif current is None:
            # Helm adds a probe the live Deployment does not carry; nothing to unstick.
            continue
        else:
            operations.append({'op': 'replace', 'path': path, 'value': wanted})
        changes.append(f"{probe} {','.join(sorted(handlers(current))) or 'none'}"
                       f" -> {','.join(sorted(handlers(wanted))) or 'none'}")
    return operations, changes


def reconcile(argv, namespace=None, release=None):
    command, release_from_argv, _ = template_argv(argv)
    release = release or release_from_argv
    namespace = namespace or namespace_of(argv)
    proc = run(command)
    require(proc.returncode == 0, 'render_failed')
    wanted_deployment = rendered_deployment(load_documents(proc.stdout), release)
    want = wanted_deployment['spec']['template']['spec']['containers'][0]
    live = live_deployment(namespace, release)
    if live is None:
        print(f'{release} is not installed in {namespace}: nothing to reconcile')
        return 0
    index = container_index(live, want)
    have = live['spec']['template']['spec']['containers'][index]
    operations, changes = plan(live, index, want, have)
    if not operations:
        print(f'{release} probe handlers already match the chart render')
        return 0
    patched = run(['kubectl', '-n', namespace, 'patch', 'deployment', release,
                   '--type=json', '-p', json.dumps(operations)])
    require(patched.returncode == 0, 'patch_failed')
    for change in changes:
        print(f'reconciled {release} {change}')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        require(len(argv) > 0 and argv[0] == 'reconcile', 'command_invalid')
        options, rest = {}, []
        i = 1
        while i < len(argv):
            token = argv[i]
            if token in ('--argv-file', '--namespace', '--release'):
                require(i + 1 < len(argv), 'argv_invalid')
                options[token] = argv[i + 1]
                i += 2
                continue
            rest.append(token)
            i += 1
        require(not rest and '--argv-file' in options, 'argv_invalid')
        with open(options['--argv-file'], encoding='utf-8') as handle:
            deploy_argv = [line.rstrip('\n') for line in handle if line.strip()]
        return reconcile(deploy_argv, options.get('--namespace'), options.get('--release'))
    except Refused as error:
        print(f'LISTEN_PROBE_RECONCILE_REFUSED {error}', file=sys.stderr)
        return 3
    except (OSError, ValueError, KeyError, TypeError):
        # Never stringify an exception from YAML/Helm/kubectl output.
        print('LISTEN_PROBE_RECONCILE_REFUSED parse_failed', file=sys.stderr)
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
