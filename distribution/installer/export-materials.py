#!/usr/bin/env python3
"""Export immutable images only; never containers, volumes, home directories or secrets.

Default (--output DIR): stage every archive in DIR, as before.
Streaming modes, for a machine that cannot stage the set on its own disk:
  --target-dir DIR      a mounted directory on another filesystem (for example a USB disk);
  --ssh-target H:DIR    a directory on the build machine, reached over SSH.
Both stream "podman save | zstd" straight to the target, compute the SHA-256 on the stream,
verify it again on the target, and write materials.json and the archives only on the target.
They refuse, before anything is written, a target on the same filesystem as the Podman storage
(directory mode), a target without room for the remaining set plus a margin, or a target that
belongs to another release. Re-running skips archives whose checksum still verifies.
Podman stages an oci-archive image (uncompressed) in its TMPDIR before streaming it: in directory
mode TMPDIR is a folder on the target; with --ssh-target give --tmpdir on another filesystem.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading

CHUNK = 1024 * 1024
DEFAULT_MARGIN = 2 * 1024 ** 3
CREDENTIAL_RE = rb'gh[pousr]_[A-Za-z0-9]{30,}|sk-or-v1-[a-f0-9]{40,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY'


def config_from_tar(fileobj):
    """SHA-256 of the image configuration JSON in an uncompressed image tar stream (nothing extracted to disk)."""
    with tarfile.open(fileobj=fileobj, mode='r|') as archive:
        for member in archive:
            if not member.isfile() or member.size > 1024 * 1024:
                continue
            data = archive.extractfile(member).read()
            try:
                value = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(value, dict) and 'rootfs' in value and 'architecture' in value:
                return hashlib.sha256(data).hexdigest()
    raise ValueError('No image configuration in archive')


def archive_config(path):
    """Read image JSON, without extracting any archive member to the filesystem."""
    proc = subprocess.Popen(['zstd', '-dc', path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        return config_from_tar(proc.stdout)
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.terminate()
        proc.wait()


def inspect_image(ident):
    raw = subprocess.check_output(['podman', 'image', 'inspect', ident])
    meta = json.loads(raw)[0]
    if meta['Id'].removeprefix('sha256:') != ident:
        raise SystemExit('Image identity mismatch')
    if re.search(CREDENTIAL_RE, raw):
        raise SystemExit('Credential-like image metadata: ' + ident)
    return meta


def archive_format(record, meta):
    # Docker-specific configuration (for example Shell/Healthcheck) can
    # disappear during OCI conversion and change the image config ID.
    fmt = record.get('archive_format') or ('docker-archive' if 'docker.distribution' in meta['ManifestType'] else 'oci-archive')
    return fmt, ('docker' if fmt == 'docker-archive' else 'oci')


def save_command(fmt, ident):
    command = ['podman', 'save', '--format', fmt]
    if fmt == 'oci-archive':
        command.append('--uncompressed')
    return [*command, ident]


def selected_images(lock, include_public):
    return [(ident, record) for ident, record in lock['images'].items()
            if record['private_material'] or include_public]


def write_index(path_writer, lock, records):
    path_writer(json.dumps({'schema_version': 1, 'release': lock['release'], 'images': records}, indent=2) + '\n')


def export_staged(args, lock):
    """The original mode: archives staged in --output (default)."""
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / '.export.lock').open('w') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        index = args.output / 'materials.json'
        previous = json.loads(index.read_text()) if index.exists() else {}
        if previous and previous['release'] != lock['release']:
            raise SystemExit('The output directory belongs to another release.')
        records = previous.get('images', {})
        for ident, record in selected_images(lock, args.all):
            meta = inspect_image(ident)
            fmt, suffix = archive_format(record, meta)
            dest = args.output / f'{ident}.{suffix}.tar.zst'
            if not dest.exists():
                tmp = dest.with_suffix('.partial')
                with tmp.open('wb') as stream:
                    save = subprocess.Popen(save_command(fmt, ident), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    compress = subprocess.Popen(['zstd', '-T2', '-3', '-q'], stdin=save.stdout, stdout=stream)
                    save.stdout.close()
                    rc = compress.wait()
                    error = save.communicate()[1]
                if rc or save.returncode:
                    tmp.unlink(missing_ok=True)
                    raise SystemExit('Export failed: ' + error.decode()[-500:])
                tmp.replace(dest)
            config = archive_config(dest)
            if config != ident:
                raise SystemExit(f'Archive changes image identity: {ident}; not published to index.')
            with dest.open('rb') as stream:
                checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
            records[ident] = {'file': dest.name, 'sha256': checksum, 'bytes': dest.stat().st_size, 'format': fmt, 'config_id': ident}
            temp_index = index.with_suffix('.json.partial')
            temp_index.write_text(json.dumps({'schema_version': 1, 'release': lock['release'], 'images': records}, indent=2) + '\n')
            temp_index.replace(index)
            print(ident[:12], dest.stat().st_size, 'identity and checksum verified', flush=True)


# ---------------------------------------------------------------- streaming modes

class _Tee:
    """File-like reader that copies every byte it reads into a second stream."""

    def __init__(self, source, copy):
        self.source, self.copy = source, copy

    def read(self, size=-1):
        data = self.source.read(size)
        if data:
            self.copy.write(data)
        return data


def stream_image(command, sink, env=None):
    """Run command (podman save), compress with zstd and write the compressed bytes to sink.write.

    The uncompressed stream is parsed on the fly for the image configuration; the compressed stream
    is hashed on the fly. Nothing is written to any file by this function. Returns (config_sha256,
    sha256, bytes)."""
    save = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    zstd = subprocess.Popen(['zstd', '-T2', '-3', '-q'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    result, errors = {}, []

    def feed():
        try:
            tee = _Tee(save.stdout, zstd.stdin)
            result['config'] = config_from_tar(tee)
            while tee.read(CHUNK):
                pass
        except BaseException as exc:  # reported after the pipeline is drained
            result['error'] = exc
        finally:
            try:
                zstd.stdin.close()
            except OSError:
                pass
            while save.stdout.read(CHUNK):  # never leave podman blocked on a full pipe
                pass

    def drain_stderr():
        errors.append(save.stderr.read())

    workers = [threading.Thread(target=feed), threading.Thread(target=drain_stderr)]
    for worker in workers:
        worker.start()
    digest, size = hashlib.sha256(), 0
    sink_error = None
    try:
        for chunk in iter(lambda: zstd.stdout.read(CHUNK), b''):
            digest.update(chunk)
            size += len(chunk)
            sink.write(chunk)
    except BaseException as exc:
        sink_error = exc
        zstd.kill()
        save.kill()
    for worker in workers:
        worker.join()
    zrc, src = zstd.wait(), save.wait()
    for pipe in (save.stdout, save.stderr, zstd.stdout):
        pipe.close()
    if sink_error:
        raise SystemExit(f'Writing to the target failed: {sink_error}')
    if src or zrc:
        raise SystemExit('Export failed: ' + b''.join(errors).decode(errors='replace')[-500:])
    if 'error' in result:
        raise SystemExit(f'Archive check failed: {result["error"]}')
    return result['config'], digest.hexdigest(), size


def same_filesystem(a, b):
    sa, sb = os.stat(a), os.stat(b)
    if sa.st_dev == sb.st_dev:
        return True
    fa, fb = os.statvfs(a).f_fsid, os.statvfs(b).f_fsid
    return bool(fa) and fa == fb


def podman_graphroot():
    return Path(subprocess.check_output(['podman', 'info', '--format', '{{.Store.GraphRoot}}'], text=True).strip())


def sha256_file(path, from_disk=False):
    """SHA-256 of a file; from_disk drops the file's cached pages first so the bytes are read back from the disk."""
    with open(path, 'rb') as stream:
        if from_disk:
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class DirTarget:
    """A mounted directory on another filesystem."""
    tmpdir_on_target = True

    def __init__(self, path, graphroot):
        self.path = path
        self.graphroot = graphroot

    def describe(self):
        return str(self.path)

    def preflight(self):
        if not self.path.is_dir():
            raise SystemExit(f'Refused: target {self.path} is not an existing directory (mount the disk first). Nothing was changed.')
        if not os.access(self.path, os.W_OK):
            raise SystemExit(f'Refused: target {self.path} is not writable. Nothing was changed.')
        if same_filesystem(self.path, self.graphroot):
            raise SystemExit('Refused: the target is on the same filesystem as the Podman storage; use another disk '
                             'or --ssh-target. Nothing was changed.')
        return shutil.disk_usage(self.path).free

    def read_index(self):
        index = self.path / 'materials.json'
        return json.loads(index.read_text()) if index.exists() else {}

    def existing_size(self, name):
        path = self.path / name
        return path.stat().st_size if path.is_file() else None

    def checksum(self, name):
        return sha256_file(self.path / name)

    def tmpdir(self):
        """Podman's temporary directory for big files during save: on the target, never the source filesystem."""
        path = self.path / '.export-tmp'
        path.mkdir(exist_ok=True)
        return path

    def cleanup(self):
        shutil.rmtree(self.path / '.export-tmp', ignore_errors=True)

    def write_stream(self, name, produce):
        partial = self.path / (name + '.partial')
        try:
            with partial.open('wb') as stream:
                result = produce(stream)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        return partial, result

    def discard(self, partial):
        partial.unlink(missing_ok=True)

    def verify_and_publish(self, partial, name, expected):
        actual = sha256_file(partial, from_disk=True)
        if actual != expected:
            partial.unlink(missing_ok=True)
            raise SystemExit(f'Checksum on the target differs from the stream: {name}')
        partial.replace(self.path / name)

    def write_index(self, text):
        temp = self.path / 'materials.json.partial'
        temp.write_text(text)
        with temp.open('rb') as stream:
            os.fsync(stream.fileno())
        temp.replace(self.path / 'materials.json')


class SshTarget:
    """A directory on the build machine, reached with ssh (key login; the directory must exist)."""
    tmpdir_on_target = False

    def __init__(self, spec, ssh_options):
        host, sep, path = spec.partition(':')
        if not sep or not host or not path.startswith('/'):
            raise SystemExit('--ssh-target must look like user@host:/absolute/dir')
        self.host, self.path = host, path.rstrip('/') or '/'
        self.base = ['ssh', '-o', 'BatchMode=yes', *ssh_options, '--', host]

    def describe(self):
        return f'{self.host}:{self.path}'

    def _q(self, name=''):
        return shlex.quote(self.path + ('/' + name if name else ''))

    def run(self, script, check=True, **kw):
        result = subprocess.run([*self.base, script], capture_output=True, **kw)
        if check and result.returncode:
            raise SystemExit(f'Remote command failed on the target ({result.returncode}): '
                             + result.stderr.decode(errors='replace')[-300:])
        return result

    def preflight(self):
        script = (f'test -d {self._q()} && test -w {self._q()} || exit 3; '
                  f'df -Pk {self._q()} | tail -n 1')
        result = self.run(script, check=False)
        if result.returncode == 3:
            raise SystemExit(f'Refused: target {self.describe()} is not an existing writable directory. Nothing was changed.')
        if result.returncode:
            raise SystemExit('Refused: cannot reach the target over ssh: '
                             + result.stderr.decode(errors='replace')[-300:] + ' Nothing was changed.')
        return int(result.stdout.decode().split()[3]) * 1024

    def read_index(self):
        result = self.run(f'if test -f {self._q("materials.json")}; then cat {self._q("materials.json")}; fi')
        return json.loads(result.stdout) if result.stdout.strip() else {}

    def existing_size(self, name):
        result = self.run(f'if test -f {self._q(name)}; then wc -c < {self._q(name)}; fi')
        text = result.stdout.decode().strip()
        return int(text) if text else None

    def checksum(self, name):
        return self.run(f'sha256sum {self._q(name)}').stdout.decode().split()[0]

    def cleanup(self):
        pass

    def write_stream(self, name, produce):
        partial = name + '.partial'
        proc = subprocess.Popen([*self.base, f'cat > {self._q(partial)}'], stdin=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        try:
            try:
                result = produce(proc.stdin)
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                error = proc.stderr.read()
                proc.stderr.close()
                rc = proc.wait()
            if rc:
                raise SystemExit(f'Writing on the target failed ({rc}): ' + error.decode(errors='replace')[-300:])
        except BaseException:
            self.discard(partial)
            raise
        return partial, result

    def discard(self, partial):
        self.run(f'rm -f {self._q(partial)}', check=False)

    def verify_and_publish(self, partial, name, expected):
        actual = self.checksum(partial)
        if actual != expected:
            self.run(f'rm -f {self._q(partial)}', check=False)
            raise SystemExit(f'Checksum on the target differs from the stream: {name}')
        self.run(f'mv -f {self._q(partial)} {self._q(name)}')

    def write_index(self, text):
        temp = 'materials.json.partial'
        self.run(f'cat > {self._q(temp)} && mv -f {self._q(temp)} {self._q("materials.json")}', input=text.encode())


def plan_stream(lock, target, images, metas, margin):
    """Read-only preflight. Returns (records, todo, free, remaining, spool). Refuses before anything is written.

    spool: the largest uncompressed image still to export as oci-archive. Podman stages an oci-archive as an
    OCI layout in its temporary directory for big files (TMPDIR) before it streams the tar, so that much room
    is needed there for one image at a time (docker-archive streams without it)."""
    free = target.preflight()
    previous = target.read_index()
    if previous and previous.get('release') != lock['release']:
        raise SystemExit('Refused: the target belongs to another release. Nothing was changed.')
    records = dict(previous.get('images', {}))
    todo, remaining, spool = [], 0, 0
    for ident, record in images:
        old = records.get(ident)
        size = target.existing_size(old['file']) if old else None
        done = old is not None and size == old.get('bytes')
        todo.append((ident, record, done))
        if not done:
            # Upper bound: the uncompressed image size (the archive is compressed and smaller).
            raw = int(record.get('size') or metas[ident].get('Size') or 0)
            remaining += raw
            if archive_format(record, metas[ident])[0] == 'oci-archive':
                spool = max(spool, raw)
    need = remaining + margin + (spool if target.tmpdir_on_target else 0)
    if free < need:
        raise SystemExit(f'Refused: the target has {free} bytes free, the remaining set needs up to {need} bytes '
                         f'(archives {remaining}, podman spool {spool if target.tmpdir_on_target else 0}, margin '
                         f'{margin}). Nothing was changed.')
    return records, todo, free, remaining, spool


def check_spool(tmpdir, graphroot, spool, margin):
    """--ssh-target: podman's TMPDIR for oci-archive images must be on another filesystem with room for one image."""
    if not spool:
        return
    if tmpdir is None:
        raise SystemExit(f'Refused: the set has oci-archive images (podman stages up to {spool} bytes per image in its '
                         'temporary directory); give --tmpdir on another filesystem than the Podman storage, for '
                         'example a USB disk. Nothing was changed.')
    if not tmpdir.is_dir() or not os.access(tmpdir, os.W_OK):
        raise SystemExit(f'Refused: --tmpdir {tmpdir} is not an existing writable directory. Nothing was changed.')
    if same_filesystem(tmpdir, graphroot):
        raise SystemExit('Refused: --tmpdir is on the same filesystem as the Podman storage. Nothing was changed.')
    free = shutil.disk_usage(tmpdir).free
    if free < spool + margin:
        raise SystemExit(f'Refused: --tmpdir has {free} bytes free, podman needs up to {spool} bytes plus a margin of '
                         f'{margin}. Nothing was changed.')


def export_stream(args, lock):
    graphroot = args.graphroot or podman_graphroot()
    if args.target_dir:
        target = DirTarget(args.target_dir.resolve(), graphroot)
    else:
        target = SshTarget(args.ssh_target, args.ssh_option or [])
    images = selected_images(lock, args.all)
    # Inspect every image first (identity, credential-like metadata): refusals before any write.
    metas = {ident: inspect_image(ident) for ident, _ in images}
    records, todo, free, remaining, spool = plan_stream(lock, target, images, metas, args.margin)
    if not target.tmpdir_on_target:
        check_spool(args.tmpdir, graphroot, spool, args.margin)
    print(f'target {target.describe()}: {free} bytes free, remaining set up to {remaining} bytes, '
          f'podman spool up to {spool} bytes', flush=True)
    if args.preflight_only:
        print('Preflight passed; nothing was written.', flush=True)
        return
    # One exporter at a time: lock the (read-only) lock file itself, nothing is created for it.
    with args.lock.open('rb') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another export with this lock file is running.')
        env = dict(os.environ)
        tmp = target.tmpdir() if target.tmpdir_on_target else args.tmpdir
        if tmp is not None:
            env['TMPDIR'] = str(tmp)
        try:
            for ident, record, done in todo:
                fmt, suffix = archive_format(record, metas[ident])
                name = f'{ident}.{suffix}.tar.zst'
                if done and records[ident]['file'] == name and target.checksum(name) == records[ident]['sha256']:
                    print(ident[:12], records[ident]['bytes'], 'already on the target, checksum verified', flush=True)
                    continue
                partial, (config, checksum, size) = target.write_stream(
                    name, lambda sink: stream_image(save_command(fmt, ident), sink, env))
                if config != ident:
                    target.discard(partial)
                    raise SystemExit(f'Archive changes image identity: {ident}; not published to index.')
                target.verify_and_publish(partial, name, checksum)
                records[ident] = {'file': name, 'sha256': checksum, 'bytes': size, 'format': fmt, 'config_id': ident}
                write_index(target.write_index, lock, records)
                print(ident[:12], size, 'streamed; identity and checksum verified on the target', flush=True)
            write_index(target.write_index, lock, records)
        finally:
            target.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--lock', type=Path, required=True)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument('--output', type=Path, help='Stage the archives in this directory (default mode)')
    where.add_argument('--target-dir', type=Path, help='Stream to a mounted directory on another filesystem')
    where.add_argument('--ssh-target', help='Stream to user@host:/absolute/dir over ssh')
    parser.add_argument('--all', action='store_true', help='Include public images for image-offline installation')
    parser.add_argument('--ssh-option', action='append', help='Extra ssh argument, repeatable (for example -i, -p)')
    parser.add_argument('--margin', type=int, default=DEFAULT_MARGIN, help='Free bytes to keep on the target')
    parser.add_argument('--graphroot', type=Path, help='Podman storage directory (default: podman info)')
    parser.add_argument('--tmpdir', type=Path, help='--ssh-target: TMPDIR for podman save (needed for oci-archive images), on another filesystem')
    parser.add_argument('--preflight-only', action='store_true', help='Streaming modes: check and exit, write nothing')
    args = parser.parse_args(argv)
    os.umask(0o077)
    lock = json.loads(args.lock.read_text())
    if args.output:
        export_staged(args, lock)
    else:
        export_stream(args, lock)


if __name__ == '__main__':
    sys.exit(main())
