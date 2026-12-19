"""Archive a completed sampler day for offline replay (P0-09)."""
import argparse
from contextlib import closing, nullcontext
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory

from . import publication


_DATABASES = ('strategy-lab-simulation.sqlite3', 'strategy-lab-settlement.sqlite3')
# Sampler UTC timestamps and the numeric revisions used in offline replays.
_SNAPSHOT = re.compile(r'(?:schedule|odds|plan|scores|day-report)-'
                       r'(?:[0-9]{8}T[0-9]{12}Z|[0-9]+(?:-[0-9]+)?)\.json')


def _checked_path(path):
    path = path.absolute()
    if sys.platform == 'darwin' and len(path.parts) > 1 and path.parts[1] in {'var', 'tmp'}:
        root = Path('/' + path.parts[1])
        target = Path('/private') / root.name
        if root.is_symlink() and root.resolve(strict=True) == target:
            path = target.joinpath(*path.parts[2:])
    if any(part.is_symlink() for part in (*path.parents, path)):
        raise ValueError('archive paths must not contain symlinks')
    return path.resolve()


def _inventory(source):
    # The batch digest omits older revisions, file replacement and byte-only edits.
    state = {}
    for path in (source, *source.iterdir()):
        info = path.lstat()
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ValueError('symlink or special file in sampler directory')
        state[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if path != source and path.name in _DATABASES:
            # Even mode=ro can create -shm/-wal during publication.audit.
            with path.open('rb') as stream:
                if stream.read(20)[18:20] != b'\x01\x01':
                    raise ValueError('expected a rollback-mode SQLite ledger')
    return state


def _copy(path, target):
    if path.name in _DATABASES:
        with (closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db,
              closing(sqlite3.connect(target)) as backup):
            db.backup(backup)
    elif path.name == 'odds-attempts.jsonl' or _SNAPSHOT.fullmatch(path.name):
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as src, target.open('xb') as dst:
            shutil.copyfileobj(src, dst)
    else:
        return
    target.chmod(0o600)


def _publish(stage, destination):
    """Plain rename can replace an existing empty directory on POSIX."""
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(stage), os.fsencode(destination)
    if sys.platform == 'darwin':
        result = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    elif sys.platform == 'linux' and hasattr(libc, 'renameat2'):
        result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError('exclusive directory rename unavailable')
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)


def save(source: Path, destination: Path) -> dict:
    source, destination = _checked_path(source), _checked_path(destination)
    if source.is_relative_to(destination) or any(p.exists() and p.samefile(source) for p in destination.parents):
        raise ValueError('archive and sampler directories overlap')
    if destination.exists():
        raise FileExistsError(destination)
    before = _inventory(source)
    lockfile = source / 'sampler.lock'
    with (lockfile.open('rb') if lockfile in before else nullcontext()) as lock:
        if lock is not None:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        evidence = publication.audit(source, require_final=True)[0]
        if _inventory(source) != before:
            raise ValueError('sampler directory changed during audit')
        _checked_path(destination.parent).mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as scratch:
            stage = Path(scratch) / 'day'
            stage.mkdir(mode=0o700)
            for path in before:
                if path != source:
                    _copy(path, stage / path.name)
            replay = publication.audit(stage, require_final=True)[0]
            if replay['batch_id'] != evidence['batch_id'] or _inventory(source) != before:
                raise ValueError('archive batch or sampler directory changed')
            _publish(stage, _checked_path(destination))
            return replay


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-dir', required=True, type=Path)
    parser.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(save(args.live_dir, args.destination), ensure_ascii=False, allow_nan=False))
