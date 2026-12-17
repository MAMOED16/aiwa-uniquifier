"""A real export with process CPU/RSS samples and system-wide AGX counters.
Usage: python -m tools.profile_resources SOURCE --settings BATCH_JSON --output DIR
GPU kernel timings come from Core Image tasks, not inferred from system load.
"""
import argparse
import json
import plistlib
import subprocess
import threading
import time
from pathlib import Path
from unicalisator.core import Settings, run_batch, MIN_TARGET_MB, MAX_TARGET_MB


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('--settings',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=Path('outputs/resources'))
    args=parser.parse_args()
    cfg=json.loads(args.settings.read_text())['settings']
    if 'max_bytes' in cfg: cfg['target_mb']=max(MIN_TARGET_MB,min(MAX_TARGET_MB,round(cfg.pop('max_bytes')/1e6)))
    cfg.update(variants=1,workers=1,diagnostics=True)
    samples=[]; processes={}; lock=threading.Lock(); stop=threading.Event(); began=time.monotonic()
    def emit(e):
        with lock:
            if e['stage']=='process_started': processes[e['pid']]=e['phase']
            if e['stage']=='process_finished':
                for pid in list(processes):
                    if processes[pid]==e['phase']: processes.pop(pid)
        if e['stage'] in ('process_finished','backend','complete','failed'):
            print(json.dumps(dict(at=round(time.monotonic()-began,2),**e),ensure_ascii=False),flush=True)
    def monitor():
        while not stop.wait(1):
            with lock: active=dict(processes)
            row=dict(at=time.monotonic()-began,processes=[])
            if active:
                proc=subprocess.run(['ps','-p',','.join(map(str,active)),'-o','pid=,%cpu=,rss='],capture_output=True,text=True)
                for line in proc.stdout.splitlines():
                    pid,cpu,rss=line.split()
                    row['processes'].append(dict(pid=int(pid),phase=active.get(int(pid)),cpu_percent=float(cpu),rss_mb=int(rss)/1024))
            try:
                data=plistlib.loads(subprocess.check_output(['ioreg','-a','-r','-c','IOAccelerator','-d','1']))
                stats=data[0].get('PerformanceStatistics',{})
                row['system_gpu_percent']=stats.get('Device Utilization %')
            except Exception as e: row['gpu_counter_error']=str(e)
            samples.append(row)
    monitor_thread=threading.Thread(target=monitor,daemon=True);monitor_thread.start()
    try:
        result=run_batch(args.source,args.output,Settings(**cfg),emit)
    finally:
        stop.set();monitor_thread.join(timeout=5)
    summary=dict(source=str(args.source),settings=cfg,elapsed=time.monotonic()-began,result=result,samples=samples,
        notes=['ps CPU: 100% represents one CPU core; approximate sampled values',
               'IORegistry GPU counter is system-wide and may include other apps; no process attribution',
               'Core Image kernel timing is instrumented with completion waits; diagnostic run may affect throughput',
               'Media engine utilization percentage is not available without privileged counters'])
    target=args.output/f'resource-profile-{time.time_ns()}.json'
    target.write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print('PROFILE',target,flush=True)
    return bool(result['failed'])


if __name__=='__main__': raise SystemExit(main())
