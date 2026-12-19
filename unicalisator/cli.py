import argparse
import json
import signal
import threading
from pathlib import Path
from .core import Settings, run_batch


def main():
    p = argparse.ArgumentParser(description="Пакетный экспорт MP4/HEVC")
    p.add_argument('source', type=Path, nargs='+')
    p.add_argument('--output', type=Path, default=Path('outputs'))
    p.add_argument('--settings', type=Path, help='JSON с полями Settings')
    p.add_argument('--variants', type=int)
    p.add_argument('--short-side', type=int, choices=[0,720,1080])
    p.add_argument('--workers', type=int, help='Число одновременных заданий, 0 — все')
    p.add_argument('--speech-mono', action='store_true', help='Моно AAC, речь 64 кбит/с, заставка 32 кбит/с')
    p.add_argument('--target-mb', type=int)
    p.add_argument('--fps', type=int)
    p.add_argument('--mode', choices=['fast', 'quality'], help='fast — Apple Q или NVENC CQ, quality — x265 в два прохода')
    p.add_argument('--cfr', action='store_true', help='Постоянный FPS в том числе на заставке')
    p.add_argument('--no-tail',action='store_true')
    args = p.parse_args()
    values = json.loads(args.settings.read_text()) if args.settings else {}
    values.pop('seed',None)
    if args.mode is not None:
        values.pop('encoder', None)
    if args.cfr: values['compact_tail']=False
    if args.no_tail: values['extend']=False
    if args.speech_mono: values['speech_mono']=True
    for key in ('variants','short_side','workers','target_mb','fps','mode'):
        if getattr(args,key) is not None:
            values[key] = getattr(args,key)
    cancel = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        result = run_batch(args.source, args.output, Settings(**values),
                           lambda e: print(json.dumps(e, ensure_ascii=False), flush=True), cancel)
        print(json.dumps({k:result[k] for k in ('folder','completed','failed','cancelled')}, ensure_ascii=False, indent=2))
        return 130 if result['cancelled'] else 1 if result['failed'] else 0
    except Exception as exc:
        p.exit(1, f"Ошибка: {exc}\n")


if __name__ == '__main__':
    raise SystemExit(main())
