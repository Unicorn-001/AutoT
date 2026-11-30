"""Passive PID-tree monitor. Run from the repository with python -m tools.benchmarks.resource_monitor."""
import argparse
import csv
import os
import time

from .common import (GIB, MIB, RunDirectory, alias, clock_flags, distribution,
                     metadata, optional, positive_float, positive_int)


class ProcessTree:
    def __init__(self, psutil, pid):
        self.psutil = psutil
        self.root = psutil.Process(pid)
        self.created = self.root.create_time()
        self.previous = {}
        self.cumulative = 0.0
        self.initialized = False

    def sample(self, now):
        errors = []
        current = {}
        rss = threads = 0
        cpu_pct = 0.0
        try:
            if self.root.create_time() != self.created or not self.root.is_running():
                raise self.psutil.NoSuchProcess(self.root.pid)
            processes = {p.pid: p for p in [self.root, *self.root.children(recursive=True)]}
        except (self.psutil.Error, OSError):
            return dict(cpu_one_core_pct=None, rss_gib=None, threads=None, processes=0,
                        cpu_seconds_observed=self.cumulative, reasons=['target_unavailable_or_reused'])
        for pid, p in processes.items():
            try:
                with p.oneshot():
                    identity = (pid, p.create_time())
                    cpu = sum(p.cpu_times()[:2])
                    memory = p.memory_info().rss
                    nthreads = p.num_threads()
                previous = self.previous.get(identity)
                if previous:
                    delta = cpu - previous[0]
                    elapsed = now - previous[1]
                    if delta < 0 or elapsed <= 0:
                        errors.append('invalid_cpu_delta')
                    else:
                        self.cumulative += delta
                        cpu_pct += delta / elapsed * 100
                elif self.initialized:
                    errors.append('new_process_partial_cpu')
                current[identity] = (cpu, now)
                rss += memory
                threads += nthreads
            except (self.psutil.Error, OSError):
                errors.append('process_measurement_unavailable')
        if self.previous.keys() - current.keys():
            errors.append('process_disappeared_partial_cpu')
        self.previous = current
        self.initialized = True
        return dict(cpu_one_core_pct=cpu_pct if not errors else None,
                    rss_gib=rss / GIB if not errors else None,
                    threads=threads, processes=len(current),
                    cpu_seconds_observed=self.cumulative, reasons=sorted(set(errors)))


def rate(current, previous, field, seconds):
    if current is None or previous is None or seconds <= 0:
        return None
    delta = getattr(current, field) - getattr(previous, field)
    return delta / seconds / MIB if delta >= 0 else None


def summarize(rows, duration_wall, duration_monotonic, phase, reasons):
    valid = [r for r in rows if r['sample_class'] != 'unavailable']
    unavailable = len(rows) - len(valid)
    coverage = len(valid) / len(rows) if rows else 0.0
    groups = {}
    for kind in ('idle', 'workload', 'unavailable'):
        selected = [r for r in rows if r['sample_class'] == kind]
        groups[kind] = dict(samples=len(selected), metrics={
            key: distribution([r[key] for r in selected if r[key] is not None])
            for key in ('cpu_one_core_pct', 'cpu_capacity_pct', 'rss_gib', 'host_cpu_pct')})
    return dict(valid=bool(rows) and not reasons and unavailable == 0,
                incomplete=not rows or unavailable > 0 or 'interrupted' in reasons,
                invalid_reasons=sorted(set(reasons)), phase=phase,
                duration_wall_s=duration_wall, duration_monotonic_s=duration_monotonic,
                samples=len(rows), valid_samples=len(valid), coverage_fraction=coverage,
                valid_observed_monotonic_s=sum(r['interval_monotonic_s'] for r in valid),
                cpu_seconds_observed=rows[-1]['cpu_seconds_observed'] if rows else 0,
                groups=groups,
                counter_coverage={key: sum(r[key] is not None for r in rows) / len(rows) if rows else 0
                                  for key in ('host_cpu_pct', 'host_available_ram_gib',
                                              'host_net_recv_mib_s', 'host_disk_read_mib_s')},
                limitations=['CPU seconds are observed deltas, a lower bound when processes exit between samples.',
                             'Sampled memory is not a guaranteed peak; summed RSS can double-count shared pages.',
                             'Host counters include other applications and monitor overhead.',
                             'RUNNING means PID identity exists, not that a workload succeeded.',
                             'Clock anomalies cannot distinguish suspension from clock adjustment.',
                             'Logical CPU normalization does not account for quotas, affinity or heterogeneous cores.'])


def monitor(args, psutil):
    tree = ProcessTree(psutil, args.pid)
    with RunDirectory() as output:
        meta = metadata(args.machine_alias, psutil)
        cpus = meta['logical_cpus']
        meta.update(run_id=output.run_id, mode='resource-monitor', interval_s=args.interval,
                    requested_duration_s=args.duration, phase=args.phase,
                    worker_configuration='external target; not inspected', fixture_checksum=None,
                    cache_policy='external target; unknown', cpu_normalization='host logical CPUs',
                    target_creation_time=tree.created)
        output.write('metadata.json', meta)
        handle = output.open('samples.csv')
        writer = None
        rows, reasons = [], []
        start_wall, start_mono = time.time(), time.monotonic()
        previous_wall, previous_mono = start_wall, start_mono
        baseline = tree.sample(start_mono)
        reasons.extend(baseline['reasons'])
        previous_net = optional(psutil.net_io_counters)
        previous_disk = optional(psutil.disk_io_counters)
        optional(lambda: psutil.cpu_percent(None))
        try:
            while time.monotonic() - start_mono < args.duration:
                time.sleep(min(args.interval, max(0, args.duration - (time.monotonic() - start_mono))))
                wall, mono = time.time(), time.monotonic()
                dt = mono - previous_mono
                flags = clock_flags(wall - previous_wall, dt, args.interval)
                process = tree.sample(mono)
                flags.extend(process.pop('reasons'))
                mem = optional(psutil.virtual_memory)
                swap = optional(psutil.swap_memory)
                net = optional(psutil.net_io_counters)
                disk = optional(psutil.disk_io_counters)
                row = dict(wall_unix_s=wall, elapsed_wall_s=wall-start_wall,
                           elapsed_monotonic_s=mono-start_mono, interval_monotonic_s=dt,
                           interval_wall_s=wall-previous_wall,
                           sample_class='unavailable' if flags else args.phase,
                           flags=';'.join(sorted(set(flags))), **process,
                           cpu_capacity_pct=process['cpu_one_core_pct'] / cpus
                           if cpus and process['cpu_one_core_pct'] is not None else None,
                           host_cpu_pct=optional(lambda: psutil.cpu_percent(None)),
                           host_available_ram_gib=mem.available / GIB if mem else None,
                           host_ram_pct=mem.percent if mem else None,
                           host_swap_gib=swap.used / GIB if swap else None,
                           host_net_recv_mib_s=rate(net, previous_net, 'bytes_recv', dt),
                           host_net_sent_mib_s=rate(net, previous_net, 'bytes_sent', dt),
                           host_disk_read_mib_s=rate(disk, previous_disk, 'read_bytes', dt),
                           host_disk_write_mib_s=rate(disk, previous_disk, 'write_bytes', dt))
                if flags:
                    # Counter windows spanning a gap are not comparable rates.
                    for key in list(row):
                        if key.endswith('_pct') or key.endswith('_mib_s'):
                            row[key] = None
                if writer is None:
                    writer = csv.DictWriter(handle, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                handle.flush()
                rows.append(row)
                reasons.extend(flags)
                previous_wall, previous_mono = wall, mono
                previous_net, previous_disk = net, disk
        except KeyboardInterrupt:
            reasons.append('interrupted')
        result = summarize(rows, time.time()-start_wall, time.monotonic()-start_mono,
                           args.phase, reasons)
        output.write('report.json', result)
        print(f'benchmark-results/{output.run_id}/report.json')
        return 0 if result['valid'] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', type=positive_int, required=True)
    parser.add_argument('--machine-alias', type=alias, required=True)
    parser.add_argument('--phase', choices=('idle', 'workload'), default='workload')
    parser.add_argument('--interval', type=positive_float, default=1.0)
    parser.add_argument('--duration', type=positive_float, default=60.0, help='seconds, finite and positive')
    args = parser.parse_args()
    if args.interval < .1 or args.duration < args.interval:
        parser.error('interval must be >= 0.1 seconds and duration >= interval')
    if args.pid == os.getpid():
        parser.error('target must not be the monitor itself')
    try:
        import psutil
    except ImportError:
        parser.error('install tools/benchmarks/requirements-monitor.txt')
    try:
        return monitor(args, psutil)
    except (psutil.Error, OSError, ValueError):
        parser.exit(2, 'Monitor could not safely initialize or write artifacts. No existing output was overwritten.\n')


if __name__ == '__main__':
    raise SystemExit(main())
