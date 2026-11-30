"""Units, metadata and exclusive artifact storage (stdlib only)."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import stat
import statistics
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[2]
REVISION = 'autot-benchmark-v1'
GIB = 1024 ** 3
MIB = 1024 ** 2


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def positive_float(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('must be finite and greater than zero')
    return number


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be greater than zero')
    return number


def alias(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,39}', value):
        raise argparse.ArgumentTypeError('use a short nonpersonal machine alias (letters, digits, _ or -)')
    return value


def optional(call):
    try:
        return call()
    except Exception:
        return None


def metadata(machine, psutil=None):
    def git(*args):
        try:
            return subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True,
                                  text=True, timeout=5, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    status = git('status', '--porcelain', '--untracked-files=all')
    dependencies = sorted((d.metadata.get('Name', 'unknown'), d.version)
                          for d in importlib.metadata.distributions())
    ram = optional(psutil.virtual_memory) if psutil else None
    model = platform.processor() or None
    if platform.system() == 'Darwin':
        model = optional(lambda: subprocess.run(['sysctl', '-n', 'machdep.cpu.brand_string'],
                         capture_output=True, text=True, check=True, timeout=2).stdout.strip()) or model
    elif platform.system() == 'Linux':
        def linux_model():
            with open('/proc/cpuinfo', encoding='utf-8') as cpuinfo:
                return next((line.split(':', 1)[1].strip() for line in cpuinfo
                             if line.startswith('model name')), None)
        model = optional(linux_model) or model
    source_fingerprint = digest({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in sorted((ROOT / 'tools/benchmarks').glob('*.py'))})
    return dict(benchmark_revision=REVISION, git_commit=git('rev-parse', 'HEAD'),
                benchmark_source_fingerprint=source_fingerprint,
                git_dirty=None if status is None else bool(status),
                machine_alias=alias(machine), python=platform.python_version(),
                os=platform.system(), os_release=platform.release(),
                architecture=platform.machine(), cpu_model=model,
                physical_cpus=optional(lambda: psutil.cpu_count(logical=False)) if psutil else None,
                logical_cpus=optional(lambda: psutil.cpu_count(logical=True)) if psutil else os.cpu_count(),
                available_ram_gib=ram.available / GIB if ram else None,
                dependencies=dependencies, dependency_fingerprint=digest(dependencies))


def clock_flags(wall_delta, monotonic_delta, interval):
    reasons = []
    if monotonic_delta <= 0 or abs(wall_delta - monotonic_delta) > max(.5, interval * .2):
        reasons.append('clock_discontinuity_or_suspend')
    if monotonic_delta > interval * 2.5 or wall_delta > interval * 2.5:
        reasons.append('sampling_gap')
    return reasons


def distribution(values):
    if not values:
        return None
    return dict(n=len(values), median=statistics.median(values), min=min(values), max=max(values),
                mean=statistics.mean(values), stdev=statistics.stdev(values) if len(values) > 1 else None)


class RunDirectory:
    """No user-chosen output paths. POSIX descriptor-relative, no-follow creation.

    The repository is trusted; benchmark-results and each run must be real
    directories. On Windows reject reparse points and use exclusive creation.
    Results are private, flat, newly created files; existing files are never opened.
    """
    FILES = {'metadata.json', 'samples.csv', 'report.json', 'runs.json'}

    def __init__(self, root=ROOT):
        self.run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex
        self.path = Path(root) / 'benchmark-results' / self.run_id
        self.fd = None
        self.handles = []
        if os.name == 'posix':
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            parent = os.open(root, flags)
            try:
                try:
                    os.mkdir('benchmark-results', mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                base = os.open('benchmark-results', flags, dir_fd=parent)
                try:
                    os.mkdir(self.run_id, mode=0o700, dir_fd=base)
                    self.fd = os.open(self.run_id, flags, dir_fd=base)
                finally:
                    os.close(base)
            finally:
                os.close(parent)
        else:
            self.path.parent.mkdir(mode=0o700, exist_ok=True)
            self._check_windows(self.path.parent)
            self.path.mkdir(mode=0o700)
            self._check_windows(self.path)

    @staticmethod
    def _check_windows(path):
        for item in (path, *path.parents):
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Output reparse points and symlinks are forbidden')

    def open(self, name):
        if name not in self.FILES:
            raise ValueError('Unsupported artifact name')
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
        if self.fd is not None:
            fd = os.open(name, flags, 0o600, dir_fd=self.fd)
        else:
            self._check_windows(self.path)
            fd = os.open(self.path / name, flags, 0o600)
        handle = os.fdopen(fd, 'w', encoding='utf-8', newline='')
        self.handles.append(handle)
        return handle

    def write(self, name, value):
        handle = self.open(name)
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write('\n')
        handle.flush()

    def close(self):
        for handle in self.handles:
            handle.close()
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
