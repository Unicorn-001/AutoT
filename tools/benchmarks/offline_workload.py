"""Reproducible offline scanner/indicator/backtest benchmark; no live strategy execution."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .common import ROOT, RunDirectory, alias, distribution, metadata, positive_float, positive_int


def child_environment(temp, threads):
    # Explicit allowlist; never inherit broker credentials, dotenv, proxy or data paths.
    env = dict(HOME=str(temp), USERPROFILE=str(temp), TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp),
               AUTOT_DATA_DIR=str(temp / 'data'), TZ='UTC', LANG='C',
               OPENBLAS_NUM_THREADS=str(threads), OMP_NUM_THREADS=str(threads),
               MKL_NUM_THREADS=str(threads), VECLIB_MAXIMUM_THREADS=str(threads),
               NUMEXPR_NUM_THREADS=str(threads), BLIS_NUM_THREADS=str(threads))
    if os.name == 'nt' and 'SYSTEMROOT' in os.environ:
        env['SYSTEMROOT'] = os.environ['SYSTEMROOT']
    return env


def summarize(payload):
    runs = payload.get('runs', [])
    checksums = {r['output_checksum'] for r in runs if r['valid']}
    equivalent = len(checksums) == 1
    if not equivalent:
        for run in runs:
            run['valid'] = False
            run['invalid_reasons'].append('output_equivalence_failed')
            run['symbols_per_second'] = None
    measured = [r for r in runs if not r['warmup']]
    valid = [r for r in measured if r['valid']]
    warmup_failed = any(not r['valid'] for r in runs if r['warmup'])
    return dict(valid=bool(valid) and len(valid) == len(measured) and not warmup_failed,
                measured_runs=len(measured), valid_runs=len(valid),
                coverage_fraction=len(valid)/len(measured) if measured else 0,
                warmup_failed=warmup_failed, output_equivalent=equivalent,
                output_checksum=next(iter(checksums)) if equivalent else None,
                metrics={key: distribution([r[key] for r in valid if r[key] is not None])
                         for key in ('duration_s', 'analysis_s', 'processing_wall_s', 'fixture_loading_s', 'cpu_seconds',
                                     'symbols_per_second', 'peak_sampled_rss_gib', 'processing_worker_s')})


def run(args):
    import psutil
    config = dict(symbols=args.symbols, bars=args.bars, workers=args.workers,
                  warmup=args.warmup, repeats=args.repeats, sample_interval=args.sample_interval)
    with RunDirectory() as output:
        meta = metadata(args.machine_alias, psutil)
        meta.update(run_id=output.run_id, mode='offline-indicators-backtest-scanner-v1',
                    configuration=config, worker_threads=args.workers, numeric_threads=args.numeric_threads,
                    cache_policy='resident immutable fixtures; deep copy per scan; same child for warmup and repeats',
                    startup_in_timing=False, fixture_checksum=None)
        payload = {}
        try:
            with tempfile.TemporaryDirectory(prefix='autot-benchmark-') as directory:
                temp = Path(directory).resolve()
                completed = subprocess.run([sys.executable, '-I', '-B',
                    str(ROOT / 'tools/benchmarks/offline_worker.py')],
                    input=json.dumps(config), text=True, capture_output=True, cwd=temp,
                    env=child_environment(temp, args.numeric_threads), timeout=args.timeout)
                payload = json.loads(completed.stdout)
                if completed.returncode or payload.get('worker_error'):
                    raise ValueError('worker_failed')
            report = summarize(payload)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            # Do not export child stderr/tracebacks or exception paths.
            report = dict(valid=False, error_type=type(exc).__name__, reason='offline_worker_failed', valid_runs=0)
        meta.update({k: payload[k] for k in ('fixture_checksum', 'universe_checksum',
                     'ordered_universe', 'settings_checksum', 'equivalence_policy') if k in payload})
        output.write('metadata.json', meta)
        output.write('runs.json', payload)
        output.write('report.json', report)
        print(f'benchmark-results/{output.run_id}/report.json')
        print(json.dumps(report, sort_keys=True))
        return 0 if report['valid'] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--machine-alias', type=alias, required=True)
    parser.add_argument('--symbols', type=positive_int, default=12)
    parser.add_argument('--bars', type=positive_int, default=256)
    parser.add_argument('--workers', type=positive_int, default=1)
    parser.add_argument('--numeric-threads', type=positive_int, default=1)
    parser.add_argument('--warmup', type=int, default=1)
    parser.add_argument('--repeats', type=positive_int, default=5)
    parser.add_argument('--sample-interval', type=positive_float, default=.1)
    parser.add_argument('--timeout', type=positive_float, default=600)
    args = parser.parse_args()
    if args.warmup < 0 or args.bars < 64 or args.sample_interval < .01:
        parser.error('warmup must be >= 0, bars >= 64, sample interval >= 0.01 seconds')
    try:
        return run(args)
    except (OSError, ValueError, ImportError):
        parser.exit(2, 'Benchmark could not safely initialize dependencies or artifacts.\n')


if __name__ == '__main__':
    raise SystemExit(main())
