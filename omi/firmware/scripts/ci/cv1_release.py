#!/usr/bin/env python3
"""CV1 QA packaging and promotion. Only `publish` writes to GitHub."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import tempfile
import zipfile

import cv1_bootloader as bootloader
from cv1_bootloader import inspect_hex, read_hex, validate_build_bootloader, validate_release_hex, wire_memory, write_hex

WORKFLOW = '.github/workflows/firmware_release.yml'
ARTIFACT = 'cv1-qa-release'
SIM_REPORT = 'sim-report.json'
# The release gate needs the whole fast-lane suite plus a fuzz batch. Raise
# these as the catalog grows; never lower them to let a candidate through.
SIM_MIN_SCENARIOS = 40
SIM_MIN_FUZZ_SEEDS = 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version(value, conf, emergency=False):
    if not value:
        value = re.search(r'^CONFIG_BT_DIS_FW_REV_STR="([^"]+)"', conf.read_text(), re.M)[1]
    value = value.removeprefix('v')
    require(re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', value), 'Expected version X.Y.Z')
    major, minor, patch = map(int, value.split('.'))
    require(major <= 255 and minor <= 255 and patch <= 65535, 'Version exceeds MCUboot header fields')
    require(
        emergency or not (major == 3 and minor == 0 and 90 <= patch <= 99),
        '3.0.90-3.0.99 is reserved; set emergency_revert explicitly',
    )
    return value


def asset_names(ver):
    return [f'Omi_CV1_OTA_v{ver}.zip', f'Omi_CV1_v{ver}.hex', f'Omi_CV1_v{ver}_CPUNET.hex']


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ota_manifest(archive):
    names = archive.namelist()
    require(len(names) == len(set(names)), 'Duplicate zip members')
    manifest = json.loads(archive.read('manifest.json'))
    require(manifest.get('format-version') == 1, 'Unsupported manifest format')
    files = manifest['files']
    require(len(files) in (1, 2), 'Expected app and optional network image')
    expected = {'0': 'omi.signed.bin', '1': 'ipc_radio.bin'}
    indexes = [str(f['image_index']) for f in files]
    require('0' in indexes and len(set(indexes)) == len(indexes), 'Missing or duplicate app image')
    for item in files:
        require(expected.get(str(item['image_index'])) == item['file'], 'Unexpected image role/file')
        require(item['size'] == len(archive.read(item['file'])), 'Manifest size mismatch')
    require(set(names) == {'manifest.json', *(f['file'] for f in files)}, 'Unexpected zip members')
    return manifest


def repackage(source, target, include_network=False):
    with zipfile.ZipFile(source) as archive:
        manifest = ota_manifest(archive)
        if not include_network:
            manifest['files'] = [f for f in manifest['files'] if str(f['image_index']) == '0']
        else:
            require(len(manifest['files']) == 2, 'Network opt-in requires image 1')
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as out:
            for item in manifest['files']:
                out.writestr(item['file'], archive.read(item['file']))
            out.writestr('manifest.json', json.dumps(manifest, indent=4) + '\n')


def validate_signed_version(archive, ver):
    image = archive.read('omi.signed.bin')
    require(len(image) >= 32 and struct.unpack_from('<I', image)[0] == 0x96F3B83D, 'Invalid MCUboot app header')
    require(
        struct.unpack_from('<BBH', image, 20) == tuple(map(int, ver.split('.'))),
        'Signed MCUboot app version must equal the release version',
    )


SIM_SCENARIOS = Path('omi/firmware/omi/sim/scenarios')


def sim_catalog(root=SIM_SCENARIOS):
    """Scenario ids in this checkout (the `id:` line of each scenario YAML)."""
    ids = set()
    for path in sorted(Path(root).rglob('*.yaml')):
        match = re.search(r'^id:\s*(\S+)\s*$', path.read_text(), re.M)
        require(match is not None, f'Scenario without id: {path}')
        ids.add(match.group(1))
    return ids


def validate_sim_report(data, sha, ver, catalog=None):
    """Fail closed unless the simulator gate passed in full for exactly this source and version.

    The report must list exactly the scenario catalog of this checkout (the
    tested SHA), so a report with invented or missing rows is refused.
    """
    catalog = sim_catalog() if catalog is None else catalog
    require(isinstance(data, dict), 'Simulator report is not an object')
    require(data.get('kind') == 'omi-cv1-sim-report' and data.get('schema_version') == 1, 'Unknown simulator report')
    require(data.get('mode') == 'current', 'Simulator report must check current expectations, not --baseline')
    require(data.get('source_sha') == sha, 'Simulator report source SHA mismatch')
    require(data.get('firmware_version') == ver, 'Simulator report firmware version mismatch')
    require(data.get('selection') == ['*'], 'Simulator report must cover the whole scenario suite')
    rows = data.get('scenarios')
    require(isinstance(rows, list) and len(rows) >= SIM_MIN_SCENARIOS, 'Simulator report has too few scenarios')
    require(all(isinstance(r, dict) and r.get('verdict') == 'pass' for r in rows), 'Simulator scenario failed')
    require(len({r.get('id') for r in rows}) == len(rows), 'Simulator report repeats a scenario')
    require(catalog and {r.get('id') for r in rows} == set(catalog), 'Simulator report does not match the scenario catalog')
    counts = data.get('counts') or {}
    require(counts.get('failed') == 0 and counts.get('passed') == len(rows), 'Simulator report counts mismatch')
    fuzz = data.get('fuzz') or {}
    require(fuzz.get('verdict') == 'pass', 'Simulator fuzz batch must pass')
    require(int(fuzz.get('seeds', 0)) >= SIM_MIN_FUZZ_SEEDS, 'Simulator fuzz batch too small')
    require(data.get('verdict') == 'pass' and not data.get('failed'), 'Simulator gate did not pass')


def stage(build, out, ver, include_network, context, sim_report):
    require(sim_report is not None and Path(sim_report).is_file(), 'QA staging requires the simulator report')
    report = json.loads(Path(sim_report).read_text())
    validate_sim_report(report, context['sha'], ver)
    out.mkdir(parents=True, exist_ok=False)
    names = asset_names(ver)
    repackage(build / 'dfu_application.zip', out / names[0], include_network)
    with zipfile.ZipFile(out / names[0]) as archive:
        validate_signed_version(archive, ver)
        signed_image = archive.read('omi.signed.bin')
        signed_sha256 = hashlib.sha256(signed_image).hexdigest()
    # Merge only the pinned MCUboot and exact tested OTA app, excluding every
    # other sysbuild address (storage, UICR and network are not app-core assets).
    boot_image = validate_build_bootloader(read_hex(build / 'mcuboot/zephyr/zephyr.hex'))
    write_hex(out / names[1], wire_memory(signed_image, boot_image))
    shutil.copyfile(build / 'merged_CPUNET.hex', out / names[2])
    require(all((out / name).stat().st_size for name in names), 'Empty release asset')
    boot_regions = {path.name: inspect_hex(path) for path in out.glob('*.hex')}
    boot_regions[names[1]] = validate_release_hex(out / names[1], signed_image)
    require(boot_regions[names[2]]['kind'] == 'bootloader-free', 'CPUNET HEX must not contain app-core boot bytes')
    shutil.copyfile(sim_report, out / SIM_REPORT)
    provenance = dict(
        context,
        mode='build-only',
        boot_regions=boot_regions,
        version=ver,
        include_network_core=include_network,
        signed_sha256=signed_sha256,
        sha256={name: digest(out / name) for name in names},
        sim_report_sha256=digest(out / SIM_REPORT),
    )
    (out / 'qa-provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')


def release_source(repo, sha):
    """Git object IDs of everything in the repository that decides the released bytes."""
    folder = json.loads(gh('api', f'repos/{repo}/contents/omi?ref={sha}'))
    workflow = json.loads(gh('api', f'repos/{repo}/contents/{WORKFLOW}?ref={sha}'))
    return [item['sha'] for item in folder if item['name'] == 'firmware' and item['type'] == 'dir'], workflow['sha']


def validate_source(repo, tested, published):
    """main may move past the tested commit, but its firmware tree and release workflow may not."""
    if tested == published:
        return
    compared = json.loads(gh('api', f'repos/{repo}/compare/{tested}...{published}?per_page=1'))
    require(compared['status'] == 'ahead', 'QA source SHA must be on the published ref')
    source = release_source(repo, tested)
    require(len(source[0]) == 1, 'QA firmware tree not found')
    require(source == release_source(repo, published), 'Firmware changed since the QA source SHA; build and bench again')


def validate_run(run, workflow_id, repo, sha, run_id, run_attempt):
    require(str(run['id']) == run_id, 'QA run ID mismatch')
    require(str(run['run_attempt']) == run_attempt, 'QA run attempt mismatch')
    require(run['repository']['full_name'] == repo, 'QA repository mismatch')
    require(run['workflow_id'] == workflow_id and run['path'] == WORKFLOW, 'QA run must use this workflow')
    require(run['event'] == 'workflow_dispatch', 'QA run must be manually dispatched')
    require(run['status'] == 'completed' and run['conclusion'] == 'success', 'QA run must finish successfully')
    validate_source(repo, run['head_sha'], sha)


def validate_assets(out, run, ver, include_network, tested_signed_sha256):
    data = json.loads((out / 'qa-provenance.json').read_text())
    expected = {
        'mode': 'build-only',
        'version': ver,
        'include_network_core': include_network,
        'sha': run['head_sha'],
        'run_id': str(run['id']),
        'run_attempt': str(run['run_attempt']),
        'workflow': WORKFLOW,
        'repository': run['repository']['full_name'],
    }
    require(
        all(data.get(key) == value for key, value in expected.items()),
        'QA provenance mismatch (mode/version/source/attempt/network)',
    )
    names = asset_names(ver)
    require(set(p.name for p in out.iterdir()) == {*names, 'qa-provenance.json', SIM_REPORT}, 'Unexpected QA assets')
    require(data.get('sha256') == {name: digest(out / name) for name in names}, 'QA asset checksum mismatch')
    # Reparse the actual bytes even if an artifact's provenance was edited too.
    boot_regions = {path.name: inspect_hex(path) for path in out.glob('*.hex')}
    require(boot_regions[names[2]]['kind'] == 'bootloader-free', 'CPUNET HEX must not contain app-core boot bytes')
    require(data.get('boot_regions') == boot_regions, 'QA boot-region receipt mismatch')
    # The simulator evidence binds to the same run/attempt and source SHA as the bench receipt.
    require(data.get('sim_report_sha256') == digest(out / SIM_REPORT), 'Simulator report checksum mismatch')
    validate_sim_report(json.loads((out / SIM_REPORT).read_text()), run['head_sha'], ver)
    with zipfile.ZipFile(out / names[0]) as archive:
        manifest = ota_manifest(archive)
        validate_signed_version(archive, ver)
        require(len(manifest['files']) == (2 if include_network else 1), 'QA OTA image count mismatch')
        require(
            hashlib.sha256(archive.read('omi.signed.bin')).hexdigest() == tested_signed_sha256.lower(),
            'Bench-tested signed image SHA-256 mismatch',
        )
        validate_release_hex(out / names[1], archive.read('omi.signed.bin'))


def gh(*args):
    return subprocess.check_output(['gh', *args], text=True)


def validate_promotion_inputs(run_id, run_attempt, tested_signed_sha256):
    require(re.fullmatch(r'[1-9][0-9]*', run_id or ''), 'Publishing requires qa_run_id')
    require(re.fullmatch(r'[1-9][0-9]*', run_attempt or ''), 'Publishing requires qa_run_attempt')
    require(re.fullmatch(r'[0-9a-fA-F]{64}', tested_signed_sha256 or ''), 'Publishing requires tested_signed_sha256')


def is_secure_link_version(ver):
    """3.0.28+ needs an encrypted, bonded link (SECURE_LINK_FIRMWARE_FROM, backend/routers/firmware.py)."""
    parts = tuple(int(part) for part in str(ver).split('.')) if re.fullmatch(r'[0-9]+(\.[0-9]+){1,2}', str(ver)) else ()
    return parts >= (3, 0, 28)


def validate_policy(rollout, blocked, emergency=False, secure_link=False):
    require(re.fullmatch(r'[0-9]+', rollout) and 0 <= int(rollout) <= 100, 'rollout_percent must be 0-100')
    require(emergency or int(rollout) <= 1, 'Normal publish rollout_percent must be 0 or 1')
    # 3.0.28+ builds always publish at 0% (even on an emergency path)
    # so the release stays dark until the owner+unit pilot and explicit ramp are set.
    require(
        not secure_link or int(rollout) == 0,
        'CV1 3.0.28+ publishes at rollout_percent 0; add the owner and unit pilot to the body before any ramp',
    )
    require(blocked in ('true', 'false'), 'blocked must be true or false')


# Mirrors _POLICY_KEYS in backend/routers/firmware.py: the keys the backend reads as release policy.
POLICY_KEYS = frozenset(
    {
        'release_firmware_version',
        'minimum_firmware_required',
        'rollout_percent',
        'rollout_stage',
        'blocked',
        'allow_uid_sha256',
        'channels',
        'allow_device_sha256',
        'allow_peripheral_sha256',
        'measured_bootloader_sha256',
        'required_bootloader_sha256',
        'minimum_app_version',
        'minimum_app_version_code',
        *(f'minimum_app_version_{platform}' for platform in ('ios', 'android')),
        *(f'minimum_app_version_code_{platform}' for platform in ('ios', 'android')),
    }
)
LINE_SEPARATORS = re.compile('[\r\x0b\x0c\x85\u2028\u2029]')
UNIT_HASH = r'[0-9a-f]{64}'


def release_body_policy(body, strict=True):
    """The body's one KEY_VALUE block as {key: value}, refusing anything the backend reads as ambiguous.

    strict (3.0.28+) also refuses a line that is not key:value, as the backend does.
    """
    blocks = re.findall(r'<!-- KEY_VALUE_START\s*(.*?)\s*KEY_VALUE_END -->', body, re.DOTALL)
    require(
        len(blocks) == 1 and body.count('KEY_VALUE_START') == 1 and body.count('KEY_VALUE_END') == 1,
        'The body needs exactly one KEY_VALUE block',
    )
    require(not LINE_SEPARATORS.search(blocks[0]), 'The KEY_VALUE block may only break lines with LF')
    policy = {}
    for line in filter(None, (line.strip() for line in blocks[0].split('\n'))):
        match = re.match(r'([A-Za-z_][A-Za-z0-9_]*)\s*:(.*)', line)
        if not match:
            require(not strict, f'Not a key:value line in the KEY_VALUE block: {line[:40]!r}')
            continue
        key, value = match[1], match[2].strip()
        if key.lower() in POLICY_KEYS:
            require(key in POLICY_KEYS, f'{key} is a misspelling of a policy key')
            require(key not in policy, f'{key} appears more than once')
        policy[key] = value
    return policy


def unit_hashes(policy, key):
    raw = policy.get(key)
    if raw is None:
        return []
    units = [unit.strip() for unit in raw.split(',')]
    require(all(re.fullmatch(UNIT_HASH, unit) for unit in units), f'{key} must list lowercase SHA-256 values')
    return units


def validate_release_body(body, tag):
    """Check a CV1 release body before it is published or edited.

    3.0.28+ (cv1-release-safety.md): one block with unique policy keys, the tag's
    version, an explicit percentage, and a pilot that names the owner and the
    unit. A unit without a serial is named once per phone (allow_peripheral_sha256)
    and only with its jig receipt; it never joins a percentage, so the backend
    never offers it outside the pilot, at 100% included.
    """
    policy = release_body_policy(body, strict=False)
    ver = policy.get('release_firmware_version', '')
    require(tag == f'Omi_CV1_v{ver}', f'Tag {tag} does not match release_firmware_version:{ver or "(missing)"}')
    if not is_secure_link_version(ver):
        return policy
    policy = release_body_policy(body)
    require(
        re.fullmatch(rf'{UNIT_HASH}(,{UNIT_HASH})*', policy.get('required_bootloader_sha256', '')),
        '3.0.28+ needs required_bootloader_sha256',
    )
    for key in ('minimum_app_version', 'minimum_app_version_code'):
        require(policy.get(key), f'3.0.28+ needs {key}: the tested store app floor')
    rollout = policy.get('rollout_percent', '')
    require(re.fullmatch(r'[0-9]+', rollout) and int(rollout) <= 100, '3.0.28+ needs an explicit rollout_percent 0-100')
    stage = policy.get('rollout_stage', 'pilot')
    require(stage in ('pilot', 'ramp'), 'rollout_stage must be pilot or ramp')
    require(stage == 'ramp' or int(rollout) == 0, 'A percentage above 0 needs rollout_stage:ramp')
    owners = unit_hashes(policy, 'allow_uid_sha256')
    serials = unit_hashes(policy, 'allow_device_sha256')
    peripherals = unit_hashes(policy, 'allow_peripheral_sha256')
    require(bool(owners) == bool(serials or peripherals), 'A pilot names both the owner and the unit')
    receipts = {}
    for pair in filter(None, policy.get('measured_bootloader_sha256', '').split(',')):
        unit, _, loader = (part.strip() for part in pair.partition('='))
        require(re.fullmatch(UNIT_HASH, unit) and re.fullmatch(UNIT_HASH, loader), 'Malformed jig receipt')
        require(unit not in receipts, 'A unit has two jig receipts')
        receipts[unit] = loader
    for unit in peripherals:
        require(unit in receipts, 'Each allow_peripheral_sha256 entry needs its jig receipt in measured_bootloader_sha256')
    return policy


def promote(out, ver, include_network, run_id, run_attempt, tested_signed_sha256, repo, sha, ref):
    require(ref == 'refs/heads/main', 'Publishing is allowed only from main')
    validate_promotion_inputs(run_id, run_attempt, tested_signed_sha256)
    workflow = json.loads(gh('api', f'repos/{repo}/actions/workflows/firmware_release.yml'))
    run = json.loads(gh('api', f'repos/{repo}/actions/runs/{run_id}/attempts/{run_attempt}'))
    validate_run(run, workflow['id'], repo, sha, run_id, run_attempt)
    # Do not rebuild or repackage after download: these are the bytes tested on the bench.
    with tempfile.TemporaryDirectory() as temp:
        download = Path(temp)
        # The artifact API is run-wide, so only use the attempt-scoped name.
        gh(
            'run',
            'download',
            run_id,
            '--repo',
            repo,
            '--name',
            f'{ARTIFACT}-{run_id}-{run_attempt}',
            '--dir',
            str(download),
        )
        validate_assets(download, run, ver, include_network, tested_signed_sha256)
        shutil.copytree(download, out)
        (out.parent / 'cv1-validated-run.json').write_text(json.dumps({'run': run, 'workflow_id': workflow['id']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'stage', 'promote', 'publish', 'check-body'])
    parser.add_argument('--tag', help='check-body: the release tag, e.g. Omi_CV1_v3.0.28')
    parser.add_argument('--body', type=Path, help='check-body: a file with the full release body')
    args = parser.parse_args()
    if args.command == 'check-body':
        # Run before every edit of a published body (cv1-release-safety.md).
        require(args.tag and args.body, 'check-body needs --tag and --body')
        validate_release_body(args.body.read_text(), args.tag)
        print(f'{args.tag}: release body OK')
        return
    env = os.environ
    conf = Path('omi/firmware/omi/omi.conf')
    ver = version(env.get('VERSION_INPUT', ''), conf, env.get('EMERGENCY_REVERT') == 'true')
    publishing = env.get('PUBLISH') == 'publish'
    include_network = env.get('INCLUDE_NETWORK_CORE') == 'true'
    out = Path(env.get('OUT', str(Path(env.get('RUNNER_TEMP', '.')) / 'cv1-assets')))
    if args.command == 'prepare':
        if publishing:
            require(env['GITHUB_REF'] == 'refs/heads/main', 'Publishing is allowed only from main')
            validate_promotion_inputs(
                env.get('QA_RUN_ID', ''), env.get('QA_RUN_ATTEMPT', ''), env.get('TESTED_SIGNED_SHA256', '')
            )
        else:
            require(
                not any(env.get(key) for key in ('QA_RUN_ID', 'QA_RUN_ATTEMPT', 'TESTED_SIGNED_SHA256')),
                'QA promotion inputs are only valid when publishing',
            )
            text = conf.read_text()
            for key in ('CONFIG_BT_DIS_FW_REV_STR', 'CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION'):
                text, count = re.subn(rf'^{key}=.*$', f'{key}="{ver}"', text, flags=re.M)
                if not count:
                    text += f'\n{key}="{ver}"\n'
            conf.write_text(text)
        rollout = env.get('ROLLOUT_PERCENT', '1')
        validate_policy(
            rollout,
            env.get('BLOCKED', 'false'),
            env.get('EMERGENCY_REVERT') == 'true',
            secure_link=publishing and is_secure_link_version(ver),
        )
        with open(env['GITHUB_OUTPUT'], 'a') as output:
            output.write(f'ver={ver}\ntag=Omi_CV1_v{ver}\n')
    elif args.command == 'stage':
        require(not publishing and not env.get('QA_RUN_ID'), 'Only build-only runs may stage QA assets')
        context = {
            'sha': env['GITHUB_SHA'],
            'run_id': env['GITHUB_RUN_ID'],
            'run_attempt': env['GITHUB_RUN_ATTEMPT'],
            'workflow': WORKFLOW,
            'repository': env['GITHUB_REPOSITORY'],
        }
        report = env.get('SIM_REPORT')
        stage(Path(env['BUILD']), out, ver, include_network, context, Path(report) if report else None)
    elif args.command == 'promote':
        require(publishing, 'Promotion requires publish=publish')
        promote(
            out,
            ver,
            include_network,
            env.get('QA_RUN_ID', ''),
            env.get('QA_RUN_ATTEMPT', ''),
            env.get('TESTED_SIGNED_SHA256', ''),
            env['GITHUB_REPOSITORY'],
            env['GITHUB_SHA'],
            env['GITHUB_REF'],
        )
    else:
        require(publishing and env['GITHUB_REF'] == 'refs/heads/main', 'Publishing is allowed only from main')
        validate_promotion_inputs(
            env.get('QA_RUN_ID', ''), env.get('QA_RUN_ATTEMPT', ''), env.get('TESTED_SIGNED_SHA256', '')
        )
        validate_policy(
            env.get('ROLLOUT_PERCENT', '1'),
            env.get('BLOCKED', 'false'),
            env.get('EMERGENCY_REVERT') == 'true',
            secure_link=is_secure_link_version(ver),
        )
        # Recheck the promotion receipt and bytes immediately before the write.
        receipt = json.loads((out.parent / 'cv1-validated-run.json').read_text())
        validate_run(
            receipt['run'],
            receipt['workflow_id'],
            env['GITHUB_REPOSITORY'],
            env['GITHUB_SHA'],
            env['QA_RUN_ID'],
            env['QA_RUN_ATTEMPT'],
        )
        validate_assets(out, receipt['run'], ver, include_network, env['TESTED_SIGNED_SHA256'])
        tag = f'Omi_CV1_v{ver}'
        validate_release_body(Path(env['BODY_FILE']).read_text(), tag)
        repo = env['GITHUB_REPOSITORY']
        sha = receipt['run']['head_sha']
        # Atomic create: an existing ref (even without a release) must fail.
        gh('api', '--method', 'POST', f'repos/{repo}/git/refs', '-f', f'ref=refs/tags/{tag}', '-f', f'sha={sha}')
        tag_ref = json.loads(gh('api', f'repos/{repo}/git/ref/tags/{tag}'))
        require(tag_ref['object']['type'] == 'commit' and tag_ref['object']['sha'] == sha, 'Release tag SHA mismatch')
        gh(
            'release',
            'create',
            tag,
            '--repo',
            repo,
            '--draft',
            '--verify-tag',
            '--title',
            f'Omi CV1 Firmware v{ver}',
            '--notes-file',
            env['BODY_FILE'],
            *(str(out / name) for name in asset_names(ver)),
        )
        # GET releases/tags/{tag} never returns drafts (404), so read the draft by tag through gh.
        created = json.loads(gh('release', 'view', tag, '--repo', repo, '--json', 'isDraft,tagName'))
        require(created['isDraft'] and created['tagName'] == tag, 'Release tag or draft mismatch')
        tag_ref = json.loads(gh('api', f"repos/{repo}/git/ref/tags/{created['tagName']}"))
        require(tag_ref['object']['type'] == 'commit' and tag_ref['object']['sha'] == sha, 'Release tag SHA mismatch')
        gh('release', 'edit', tag, '--repo', repo, '--draft=false')


if __name__ == '__main__':
    main()
