from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import random
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable
from .effects import ROOT, PIANO, DEVICES, MODES, metadata_args, grade, effects_graph

PROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MIN_TARGET_MB, MAX_TARGET_MB = 10, 200


class ExportError(Exception):
    pass


class Cancelled(ExportError):
    pass


COLOR_DEFAULTS = {
    "contrast": (-10, 20), "brightness": (-8, 18), "saturation": (-6, 10),
    "gamma": (-5, 10), "warmth": (-10, 10),
}
ColorSetting = int | float | tuple[int, int]


def bounds(value):
    # Existing CLI settings can still specify one fixed value.
    if isinstance(value, (float, int)):
        value = (value, value)
    if (not isinstance(value, (tuple, list)) or len(value) != 2
            or not all(isinstance(v, (int, float)) for v in value)
            or not -30 <= value[0] <= value[1] <= 30):
        raise ExportError("Диапазон цвета должен быть в пределах от −30 до +30.")
    return value


def source_seed(seed, number):
    """Let the UI preview the same recipe for each file in a multi-file batch."""
    return seed if number == 0 else random.Random(f"source:{seed}:{number}").getrandbits(64)


def color_values(cfg, index):
    rng = random.Random(f"color:{cfg.seed}:{index}")
    drawn = {name: rng.uniform(*bounds(getattr(cfg, name))) if cfg.color else 0
             for name in COLOR_DEFAULTS}
    return dict(contrast=1+drawn['contrast']/1000, brightness=drawn['brightness']/3000,
                saturation=1+drawn['saturation']/100, gamma=1+drawn['gamma']/100,
                red=1+drawn['warmth']/300, blue=1-drawn['warmth']/300)


@dataclass(frozen=True)
class Settings:
    variants: int = 1
    short_side: int = 0
    fps: float = 60
    speed_min: float = .95
    speed_max: float = 1.05
    duration_min: float = 600
    duration_max: float = 720
    extend: bool = True
    music: str = PIANO
    image: str = ""
    color: bool = True
    black_frames: bool = True
    pitch_cents: float = 0
    audio_kbps: int = 128
    target_mb: int = 100
    workers: int = 0  # zero selects all jobs in the current batch
    speech_mono: bool = False
    contrast: ColorSetting = COLOR_DEFAULTS["contrast"]
    saturation: ColorSetting = COLOR_DEFAULTS["saturation"]
    gamma: ColorSetting = COLOR_DEFAULTS["gamma"]
    brightness: ColorSetting = COLOR_DEFAULTS["brightness"]
    warmth: ColorSetting = COLOR_DEFAULTS["warmth"]
    overlay: str = ""
    opacity: int = 3
    blend: str = "normal"
    blur: float = 0
    device: str = "random"
    mode: str = "fast"
    compact_tail: bool = True
    encoder: str = "auto"
    mac_gpu: bool = True
    diagnostics: bool = False
    cache_tail: bool = True
    seed: int = field(default_factory=lambda: secrets.randbelow(2_000_000_001))

    def validate(self):
        if not 1 <= self.variants <= 1000:
            raise ExportError("Количество вариантов: от 1 до 1000.")
        if self.short_side not in (0, 720, 1080):
            raise ExportError("Короткая сторона: исходная, 720 или 1080.")
        values = (self.fps, self.speed_min, self.speed_max, self.duration_min,
                  self.duration_max, self.pitch_cents)
        if not all(math.isfinite(v) for v in values):
            raise ExportError("Параметры должны быть конечными числами.")
        if not 25 <= self.fps <= 90 or not .90 <= self.speed_min <= self.speed_max <= 1.10:
            raise ExportError("FPS: 25–90; скорость: 0,90–1,10.")
        if not 0 < self.duration_min <= self.duration_max <= 3600:
            raise ExportError("Некорректный диапазон длительности.")
        if self.workers < 0 or self.audio_kbps not in (128, 160, 192):
            raise ExportError("Укажите 0 для всех заданий или положительное число. Стерео AAC 128, 160 или 192 кбит/с.")
        if not MIN_TARGET_MB <= self.target_mb <= MAX_TARGET_MB:
            raise ExportError(f"Целевой размер от {MIN_TARGET_MB} до {MAX_TARGET_MB} МБ.")
        if abs(self.pitch_cents) > 25:
            raise ExportError("Питч до ±25 центов.")
        if self.blend not in MODES or not 0 <= self.opacity <= 100:
            raise ExportError("Проверьте настройки наложения.")
        if self.device not in (*DEVICES, 'random', 'none'):
            raise ExportError("Неизвестный профиль устройства.")
        if self.overlay and not Path(self.overlay).is_file():
            raise ExportError("Не найдено изображение для наложения.")
        if self.blur != 0 and not .1 <= self.blur <= 2:
            raise ExportError("Длительность размытия от 0,1 до 2 секунд.")
        for name in COLOR_DEFAULTS:
            bounds(getattr(self, name))
        if self.mode not in ("fast", "quality"):
            raise ExportError("Неизвестный режим экспорта.")
        if self.encoder not in ("auto", "hevc_videotoolbox", "hevc_nvenc", "libx265"):
            raise ExportError("Неизвестный кодировщик.")
        if self.extend and not Path(self.music).is_file():
            raise ExportError("Для заставки выберите музыкальный файл.")
        if self.extend and self.image and not Path(self.image).is_file():
            raise ExportError("Файл заставки не найден.")


@dataclass(frozen=True)
class Media:
    path: str
    width: int
    height: int
    duration: float
    video_duration: float
    video_offset: float
    audio_duration: float
    audio_offset: float
    video_index: int
    audio_index: int | None
    fps: float
    sar: float
    color_primaries: str = "unknown"
    color_transfer: str = "unknown"
    color_space: str = "unknown"


def binary(name: str) -> str:
    bundled = ROOT / 'bin' / (name + ('.exe' if os.name == 'nt' else ''))
    value = os.environ.get(f"UNICALISATOR_{name.upper()}") or (str(bundled) if bundled.is_file() else shutil.which(name))
    if not value:
        raise ExportError(f"Не найден {name}. Установите FFmpeg или задайте UNICALISATOR_{name.upper()}.")
    return value


def fraction(value: str, default=1.0) -> float:
    try:
        a, b = value.split("/") if "/" in value else value.split(":")
        return float(a) / float(b)
    except (ValueError, ZeroDivisionError, AttributeError):
        return default


def probe(path: Path) -> tuple[Media, dict]:
    p = subprocess.run([binary("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path.resolve())], creationflags=PROCESS_FLAGS, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if p.returncode:
        raise ExportError(p.stderr[-3000:])
    data = json.loads(p.stdout)
    videos = [s for s in data["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise ExportError("Видеодорожка отсутствует.")
    v = videos[0]
    if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        raise ExportError("HDR пока не поддерживается: сначала преобразуйте исходник в SDR BT.709.")
    audios = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if len(audios) > 1:
        raise ExportError("В первой версии нужен файл с одной аудиодорожкой.")
    a = audios[0] if audios else None
    vs = float(v.get("start_time", 0))
    ast = float(a.get("start_time", 0)) if a else vs
    origin = min(vs, ast)
    vd = float(v.get("duration", data["format"].get("duration", 0)))
    ad = float(a.get("duration", data["format"].get("duration", 0))) if a else 0
    width, height = v["width"], v["height"]
    sar = fraction(v.get("sample_aspect_ratio", "1:1"))
    rotation = next((float(s["rotation"]) for s in v.get("side_data_list", []) if "rotation" in s), 0)
    if round(rotation) % 180:
        width, height, sar = height, width, 1 / sar
    duration = max(vs - origin + vd, ast - origin + ad)
    if duration <= 0 or not math.isfinite(duration):
        raise ExportError("Не удалось определить длительность.")
    return Media(str(path.resolve()), width, height, duration, vd, vs-origin, ad, ast-origin,
                 v["index"], a["index"] if a else None,
                 fraction(v.get("avg_frame_rate", "30/1"), 30), sar,
                 v.get("color_primaries","unknown"), v.get("color_transfer","unknown"),
                 v.get("color_space","unknown")), data


def dimensions(media: Media, short_side: int) -> tuple[int, int]:
    w, h = media.width * media.sar, media.height
    scale = short_side / min(w, h) if short_side else 1
    return max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2)


def recipe(media: Media, cfg: Settings, index: int) -> dict:
    rng = random.Random(f"{cfg.seed}:{index}")
    speed = rng.uniform(cfg.speed_min, cfg.speed_max)
    main = math.ceil(media.duration / speed * cfg.fps) / cfg.fps
    duration = math.ceil(rng.uniform(cfg.duration_min, cfg.duration_max) * cfg.fps) / cfg.fps if cfg.extend else main
    if duration < main:
        raise ExportError("Заданная длительность меньше основного ролика. Увеличьте её или отключите заставку.")
    black = []
    if cfg.black_frames:
        n = 0
        while n < round(duration * cfg.fps):
            black.append(n)
            n += rng.randint(math.ceil(3 * cfg.fps), math.floor(6 * cfg.fps))
    return dict(index=index, speed=speed, main=main, duration=duration,
                dimensions=dimensions(media, cfg.short_side), fps=cfg.fps,
                **color_values(cfg,index),
                device=rng.choice(DEVICES) if cfg.device=='random' else cfg.device,
                blur=cfg.blur, overlay=cfg.overlay, opacity=cfg.opacity/100, blend=cfg.blend,
                loudness=rng.uniform(-17, -15), pitch=rng.uniform(-cfg.pitch_cents, cfg.pitch_cents),
                audio_kbps=64 if cfg.speech_mono else cfg.audio_kbps,
                music_kbps=32 if cfg.speech_mono else cfg.audio_kbps, black=black)


class Runner:
    def __init__(self, cancel: threading.Event, emit: Callable[[dict], None]):
        self.cancel, self.emit = cancel, emit
        self.records = []
        self.records_lock = threading.Lock()

    def run(self, args: list[str], duration=0, index=0, stage="processing", *, cwd=None) -> str:
        cmd = [binary("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
        return self.command(cmd, duration, index, stage, cwd=cwd)

    def command(self, cmd, duration=0, index=0, stage="processing", *, cwd=None):
        if self.cancel.is_set():
            raise Cancelled("Отменено")
        with tempfile.TemporaryDirectory(prefix="unicalisator-process-") as process_dir, \
             open(Path(process_dir)/"progress", "w+b") as out, \
             open(Path(process_dir)/"progress", "rb") as reader, \
             tempfile.TemporaryFile(mode="w+b") as err:
            began = time.monotonic()
            p = subprocess.Popen(cmd, stdout=out, stderr=err, cwd=cwd, creationflags=PROCESS_FLAGS)
            self.emit(dict(stage='process_started', phase=stage, index=index, pid=p.pid))
            offset = 0
            try:
                while p.poll() is None:
                    if self.cancel.wait(.2):
                        raise Cancelled("Отменено")
                    reader.seek(offset)
                    chunk = reader.read().decode(errors="replace")
                    offset = reader.tell()
                    for line in chunk.splitlines():
                        if line.startswith("out_time_us=") and duration:
                            try:
                                progress = min(.99, max(0, int(line.split("=")[1]) / 1e6 / duration))
                                self.emit(dict(index=index, stage=stage, progress=progress))
                            except ValueError:
                                pass
                err.seek(0)
                log = err.read().decode(errors="replace")
                if p.returncode:
                    raise ExportError(log[-6000:])
                return log
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
                record = dict(stage=stage, index=index, seconds=time.monotonic()-began, exit_code=p.returncode)
                with self.records_lock:
                    self.records.append(record)
                self.emit(dict(stage='process_finished', **{k:v for k,v in record.items() if k!='stage'},phase=stage))


ENCODER_NAMES = {"hevc_nvenc": "NVIDIA NVENC", "hevc_videotoolbox": "Apple VideoToolbox",
                 "libx265": "CPU · x265"}


def encoder_error(enc: str, log: str) -> str:
    message = log.strip() or "FFmpeg завершился без сообщения."
    detail = message.lower()
    hint = ""
    if enc == "hevc_nvenc":
        if "frame dimensions are less" in detail:
            hint = "Кадр слишком мал для NVENC. Увеличьте разрешение вывода."
        elif "required nvenc api" in detail or "minimum required nvidia driver" in detail:
            hint = "Версия драйвера не поддерживает нужный NVENC API. Обновите драйвер NVIDIA."
        elif "cannot load" in detail and ("nvencodeapi" in detail or "nvcuda" in detail):
            hint = "Не найдены библиотеки NVIDIA. Проверьте установку драйвера."
        elif "no capable devices" in detail or "no nvenc capable devices" in detail:
            hint = "FFmpeg не нашёл доступную видеокарту с поддержкой HEVC NVENC."
        elif "out of memory" in detail or "too many concurrent sessions" in detail:
            hint = "Закройте другие приложения, использующие NVENC, и уменьшите число одновременных вариантов."
    return "\n".join(filter(None, (ENCODER_NAMES[enc], hint, message[:1800])))


def choose_encoder(cfg: Settings, runner: Runner) -> str:
    if cfg.mode == "quality" or cfg.encoder == "libx265":
        enc = "libx265"
    elif cfg.encoder == "auto":
        enc = "hevc_videotoolbox" if platform.system() == "Darwin" else "hevc_nvenc"
    else:
        enc = cfg.encoder
    if enc == "hevc_videotoolbox" and (not cfg.mac_gpu or platform.system() != "Darwin"):
        raise ExportError("Для Apple Q нужны macOS и Metal.")
    # Use HD dimensions for NVENC. The native Apple worker requires hardware.
    options = {
        "hevc_nvenc": nvenc_args(28),
        "hevc_videotoolbox": ["-c:v", enc, "-allow_sw", "0", "-q:v", "55"],
        "libx265": ["-c:v", enc, "-preset", "medium", "-x265-params", "log-level=error:pools=2"],
    }[enc]
    size = "1280x720" if enc == "hevc_nvenc" else "128x128"
    try:
        runner.run(["-v", "error", "-f", "lavfi", "-i", f"color=s={size}:r=30",
                    "-frames:v", "3", "-an", *options, "-f", "null", "-"], stage="encoder_probe")
    except Cancelled:
        raise
    except ExportError as exc:
        detail = encoder_error(enc, str(exc))
        runner.emit(dict(stage="encoder_unavailable", encoder=enc, error=detail))
        if enc != "libx265":
            detail += "\nДля экспорта на CPU выберите режим «Качество»."
        raise ExportError(detail) from exc
    runner.emit(dict(stage="encoder", encoder=enc))
    return enc


def nvenc_args(cq: int) -> list[str]:
    return ["-c:v", "hevc_nvenc", "-pix_fmt", "yuv420p", "-preset", "p5",
            "-rc", "vbr", "-b:v", "0", "-cq", str(cq), "-bf", "3", "-spatial-aq", "1"]


def loudness_json(log: str, stage: str = "Измерение громкости") -> dict:
    # FFmpeg mixes JSON and diagnostics on stderr. Decode the last loudnorm
    # object regardless of LF, Windows CRLF, whitespace or trailing messages.
    required = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    decoder = json.JSONDecoder()
    start = log.rfind("{")
    while start >= 0:
        try:
            report, _ = decoder.raw_decode(log, start)
        except json.JSONDecodeError:
            pass
        else:
            if "input_i" in report or "input_tp" in report:
                for key in required:
                    try:
                        float(report[key])  # Silence is reported as "-inf".
                    except (KeyError, TypeError, ValueError, OverflowError):
                        raise ExportError(f"{stage}. Некорректное или отсутствующее поле {key} в отчёте FFmpeg.") from None
                return report
        start = log.rfind("{", 0, start)
    if not log.strip():
        reason = "FFmpeg вернул пустой журнал."
    elif '"input_i"' in log or '"input_tp"' in log:
        reason = "Не удалось прочитать JSON-отчёт loudnorm от FFmpeg."
    else:
        reason = "В журнале FFmpeg нет отчёта loudnorm."
    raise ExportError(f"{stage}. {reason}")


def audio_base(media: Media, rec: dict) -> str:
    # Rebuild the common timeline explicitly, retaining the original stream offset.
    filters = ["asetpts=PTS-STARTPTS", "aresample=48000", "aformat=channel_layouts=stereo",
               f"adelay={round(media.audio_offset*48000)}S:all=1", f"atempo={rec['speed']}"]
    if rec['pitch']:
        ratio = 2 ** (rec['pitch'] / 1200)
        filters += [f"asetrate={round(48000*ratio)}", "aresample=48000", f"atempo={1/ratio}"]
    filters += ["apad", f"atrim=duration={rec['main']}"]
    return ','.join(filters)


def normalize_filter(measure: dict, target: float) -> str:
    level = float(measure['input_i'])
    if not math.isfinite(level) or level < -60:
        return "anull"
    return (f"loudnorm=I={target}:TP=-2.5:LRA=11:measured_I={measure['input_i']}:"
            f"measured_TP={measure['input_tp']}:measured_LRA={measure['input_lra']}:"
            f"measured_thresh={measure['input_thresh']}:offset={measure['target_offset']}:linear=true")


def prepare_music(source: Path, target: Path, runner: Runner):
    """Make a circular music period with an overlap at its original end/start."""
    result = subprocess.run([binary("ffprobe"), "-v", "error", "-show_format", "-of", "json", str(source.resolve())], creationflags=PROCESS_FLAGS, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if result.returncode:
        raise ExportError("Не удалось прочитать музыкальный файл.")
    duration = float(json.loads(result.stdout)['format'].get('duration', 0))
    if not math.isfinite(duration) or duration <= .1:
        raise ExportError("Музыкальный файл слишком короткий или имеет неизвестную длительность.")
    cross = min(.15, duration/4)
    graph = (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=3[x][y][z];"
             f"[x]atrim=start={cross}:end={duration-cross},asetpts=PTS-STARTPTS[body];"
             f"[y]atrim=start={duration-cross}:end={duration},asetpts=PTS-STARTPTS[end];"
             f"[z]atrim=end={cross},asetpts=PTS-STARTPTS[start];"
             f"[end][start]acrossfade=d={cross}:c1=tri:c2=tri[join];"
             "[body][join]concat=n=2:v=0:a=1,loudnorm=I=-22:TP=-2.5:LRA=11,aresample=48000[out]")
    runner.run(["-i", str(source.resolve()), "-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_s16le", str(target)])


def encode_audio(audio, music, rec, mono, runner, gain_db=0):
    """Create a single AAC track before allocating the remaining bytes to video."""
    root = audio.parent
    index, main, duration = rec['index'], rec['main'], rec['duration']
    track = root/'track.m4a'
    samples = round(duration*48000)
    channels = '1' if mono else '2'
    # Keep both encoders on the same AAC frame grid. At most 1023 samples
    # of silence after speech, with no shift of the original speech timeline.
    split = min(samples, math.ceil(main*48000/1024)*1024) if mono else round(main*48000)
    tail = (samples-split)/48000
    args = ['-i',str(audio)]
    gain = f'volume={gain_db:.3f}dB,' if gain_db else ''
    filters = [f'[0:a]{gain}apad,atrim=end_sample={split},asetpts=PTS-STARTPTS[voice]']
    if tail > 0:
        args += ['-stream_loop','-1','-i',str(music)]
        filters.append(f'[1:a]{gain}atrim=end_sample={samples-split},asetpts=PTS-STARTPTS,'
                       f'afade=t=in:d={min(.3,tail/2)},afade=t=out:st={max(0,tail-.5)}:d={min(.5,tail)}[music]')
    separate = mono and tail > 0
    if tail > 0 and not separate:
        filters.append('[voice][music]concat=n=2:v=0:a=1[joined]')
    args += ['-filter_complex',';'.join(filters)]

    def output(label, rate, dest):
        return ['-map',label,'-c:a','aac','-b:a',f'{rate}k','-ar','48000','-ac',channels,
                '-map_metadata','-1',str(dest)]

    if separate:
        args += output('[voice]',rec['audio_kbps'],root/'voice.m4a')
        args += output('[music]',rec['music_kbps'],root/'music.m4a')
    else:
        args += output('[joined]' if tail > 0 else '[voice]',rec['audio_kbps'],track)
    runner.run(args,duration,index,'audio_encoding')
    if separate:
        # Preserve initial AAC priming metadata, skip the second encoder's
        # priming packet, and stream-copy both sections without another encode.
        manifest = root/'audio.ffconcat'
        manifest.write_text("ffconcat version 1.0\nfile 'voice.m4a'\n"
                            f"duration {split/48000:.12f}\nfile 'music.m4a'\ninpoint 0\n",
                            encoding='ascii', newline='\n')
        runner.run(['-copyts','-f','concat','-i',str(manifest),'-c:a','copy',str(track)],
                   duration,index,'audio_assembly')
    return track


def checked_audio(audio, music, rec, mono, runner):
    """Check the exact AAC packets that will be stream-copied into the MP4."""
    main, duration, index = rec['main'], rec['duration'], rec['index']
    gain = 0
    for attempt in range(3):
        track = encode_audio(audio, music, rec, mono, runner, gain)
        log = runner.run(['-i', str(track), '-t', str(main), '-vn', '-af',
                          'loudnorm=print_format=json', '-f', 'null', '-'], main, index, 'audio_check')
        levels = loudness_json(log, 'Проверка громкости основного ролика')
        log = runner.run(['-i', str(track), '-vn', '-af', 'loudnorm=print_format=json',
                          '-f', 'null', '-'], duration, index, 'peak_check')
        whole = loudness_json(log, 'Проверка пиков AAC')
        peak = float(whole['input_tp'])
        if peak <= -1:
            return track, levels, whole
        # Lossy encoding can overshoot the PCM ceiling. Retry from PCM only.
        gain -= peak + 2
    raise ExportError(f"Пики AAC выше допустимых: {peak} dBTP.")


def video_rate(target_mb, duration, fps, audio_bytes):
    # The M4A already includes the AAC sample table. Allow for the MP4
    # video table, interleaved chunk offsets and a small encoder margin.
    reserve = 8192 + duration * (fps*8 + 48000/1024*8)
    available = target_mb*1_000_000 - audio_bytes - reserve
    return max(100, min(30000, int(available*.99*8/duration/1000)))


def digest(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def frame_expression(frames: list[int]) -> str:
    # Balanced tree avoids FFmpeg expression recursion limits on long videos.
    if not frames:
        return "0"
    if len(frames) == 1:
        return f"eq(n,{frames[0]})"
    middle = len(frames)//2
    return f"({frame_expression(frames[:middle])}+{frame_expression(frames[middle:])})"


def render(media: Media, cfg: Settings, rec: dict, enc: str, target: Path,
           runner: Runner, source_hash: str, metal_worker=None, shared_music=None) -> tuple[Path, dict]:
    started = time.monotonic()
    i = rec['index']
    runner.emit(dict(index=i, stage="audio_analysis", progress=0))
    with tempfile.TemporaryDirectory(prefix=f".variant-{i}-", dir=target.parent.parent) as tmp:
        temp = Path(tmp).resolve()
        audio = temp / 'audio.wav'
        layout = 'mono' if cfg.speech_mono else 'stereo'
        # A mono signal played through two speakers gains about 3 LU.
        loudness = rec['loudness'] - (3 if cfg.speech_mono else 0)
        if media.audio_index is None:
            runner.run(["-f", "lavfi", "-i", f"anullsrc=r=48000:cl={layout}", "-t", str(rec['main']), "-c:a", "pcm_s16le", str(audio)])
        else:
            base = audio_base(media, rec) + f",aformat=channel_layouts={layout}"
            log = runner.run(["-i", media.path, "-map", f"0:{media.audio_index}", "-af", base+f",loudnorm=I={loudness}:TP=-2.5:LRA=11:print_format=json", "-f", "null", "-"], rec['main'], i, "audio_analysis")
            measured = loudness_json(log, "Анализ звука исходника")
            runner.run(["-i", media.path, "-map", f"0:{media.audio_index}", "-af", base+','+normalize_filter(measured, loudness), "-ar", "48000", "-c:a", "pcm_s16le", str(audio)], rec['main'], i, "audio_normalization")
        w, h = rec['dimensions']
        fps, main, duration = rec['fps'], rec['main'], rec['duration']
        tail = duration-main
        from .hardware import encode_video, slate_plan, slate_mux_args
        if tail > 0:
            rec = dict(rec, image=cfg.image)
        plan = slate_plan(rec) if cfg.compact_tail and cfg.cache_tail and tail > 0 else None
        if plan:
            rec = dict(rec, black=[n for n in rec['black'] if n < round(main*fps)])
        loop_music = shared_music
        if tail > 0 and not loop_music:
            loop_music = temp/'music-loop.wav'
            prepare_music(Path(cfg.music), loop_music, runner)
        track, levels, whole_levels = checked_audio(audio, loop_music, rec, cfg.speech_mono, runner)
        inputs = ["-i", media.path]
        native_image = None
        if metal_worker and tail > 0 and cfg.image:
            native_image = temp/'tail.png'
            runner.run(['-i',str(Path(cfg.image).resolve()),'-vf',f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1','-frames:v','1',str(native_image)])
        main_filter = (f"[0:{media.video_index}]setpts=PTS-STARTPTS,scale={w}:{h}:flags=lanczos:out_range=tv,setsar=1,"
                       f"tpad=start_duration={media.video_offset}:start_mode=clone:stop_duration={media.duration}:stop_mode=clone,"
                       f"trim=duration={media.duration},setpts=PTS/{rec['speed']},fps={fps},"
                       f"tpad=stop_duration=1:stop_mode=clone,trim=duration={main},"
                       f"{grade(rec)},format=yuv420p[vmain]")
        filters = [main_filter]
        if tail > 0:
            # Keep the nominal rate through the effects graph. Only produce
            # the required slate frames, then assign their real timestamps.
            trim = f"end_frame={plan['packets']}" if plan else f'duration={tail}'
            from .segments import slate_input
            tail_inputs, still = slate_input(rec, 1, trim, 'tail')
            inputs += tail_inputs
            filters.append(still)
            filters += ["[vmain][tail]concat=n=2:v=1:a=0[vjoined]"]
        else:
            filters += ["[vmain]null[vjoined]"]
        layer_index = None
        if cfg.overlay and cfg.opacity:
            if metal_worker:
                from .mac_gpu import prepare_layer
                rec=prepare_layer(rec,temp,runner)
            else:
                layer_index = 2 if tail > 0 else 1
                inputs += ['-i',str(Path(cfg.overlay).resolve())]
        if not metal_worker:
            filters += effects_graph(rec,layer_index)
        black = frame_expression(rec['black'])
        filters += [f"[styled]drawbox=color=black:t=fill:enable='{black}'[vout]" if rec['black'] else "[styled]null[vout]"]
        if plan and not metal_worker:
            frames, start = plan['frames'], plan['start']
            filters[-1] = filters[-1].removesuffix('[vout]') + (
                f",settb=1/600000,setpts='if(lt(N,{frames}),round(N*600000/{fps}),"
                f"{start}+(N-{frames})*{plan['step']})'[vout]")
        graph = temp/'graph.txt'
        graph.write_text(';\n'.join(filters))
        kbps = video_rate(cfg.target_mb, duration, fps, track.stat().st_size)
        part = temp/'result.mp4'
        tags = metadata_args(rec['device'])
        video = temp/'video.mp4'
        if metal_worker:
            from .mac_gpu import render_video
            def encode(segment, rate, path, stage):
                return render_video(metal_worker, media, segment, path, native_image,
                                    runner, cfg.diagnostics, stage=stage)
        else:
            from .segments import ffmpeg_encoder
            encode = ffmpeg_encoder(media, rec, runner, enc, main_filter,
                                    inputs, graph, cfg.workers)
        native_log, control = encode_video(media, rec, enc, kbps, video, runner, encode, plan)
        finish = slate_mux_args(plan) if plan else []
        runner.emit(dict(index=i,stage='muxing',progress=0))
        runner.run(['-i',str(video),'-i',str(track),'-map','0:v:0','-map','1:a:0',
            '-c','copy',*finish,'-tag:v','hvc1','-t',str(duration),*tags,str(part)],duration,i,'muxing')
        runner.emit(dict(index=i, stage="validating", progress=0))
        actual, metadata = probe(part)
        v = next(s for s in metadata['streams'] if s['codec_type']=='video')
        a = next((s for s in metadata['streams'] if s['codec_type']=='audio'), None)
        if not a or a['codec_name'] != 'aac' or a.get('channels') != (1 if cfg.speech_mono else 2):
            raise ExportError("Выходная дорожка AAC не соответствует выбранному режиму звука.")
        if abs(actual.audio_duration-duration) > 1024/48000 + .005:
            raise ExportError("Длительность звуковой дорожки не соответствует плану.")
        if v['codec_name'] != 'hevc' or (actual.width, actual.height) != (w,h):
            raise ExportError("Выходной кодек или размеры не соответствуют плану.")
        if plan:
            from .hardware import verify_timing
            verify_timing(part, plan, v)
        elif abs(actual.fps-fps) > max(.001, fps/(max(1,duration)*500000)):
            raise ExportError("Выходной FPS не соответствует плану.")
        if abs(actual.video_duration-duration) > 1/fps + .005:
            raise ExportError('Длительность видеодорожки не соответствует плану.')
        if abs(actual.duration-duration) > 1/fps + 1024/48000 + .005:
            raise ExportError(f"Длительность результата не соответствует плану: {actual.duration} / {duration}.")
        # Full verification is faster with the software decoder on Apple Silicon.
        # Limit threads across concurrent variants; keep decoding every frame.
        decode_args = ['-threads', str(min(6, max(1, (os.cpu_count() or 4)//cfg.workers)))]
        runner.run(["-v", "error", "-xerror", *decode_args, "-i", str(part), '-map','0:v:0','-an', '-fps_mode','passthrough', "-f", "null", "-"], duration, i, "validating")
        report = dict(schema_version=1, source_sha256=source_hash, output_sha256=digest(part),
                      recipe=dict(rec,overlay=cfg.overlay), settings=asdict(cfg), encoder=enc, video_backend='metal_videotoolbox' if metal_worker else 'ffmpeg', rate_control=control, cached_ffmpeg_tail=False, hardware_log=native_log if metal_worker else None, bytes=part.stat().st_size,
                      elapsed_seconds=time.monotonic()-started, audio_measurements=levels, whole_audio_measurements=whole_levels,
                      stage_timings=[r for r in runner.records if r['index']==i],
                      native_metrics=next((json.loads(line.split('=',1)[1]) for line in native_log.splitlines() if line.startswith('NATIVE_METRICS=')),None) if metal_worker else None,
                      probe=metadata, validation=dict(full_decode=True, target_mb=cfg.target_mb, geometry=True, duration=True),
                      limitations=["A/V sync requires marker test; not inferred from stream durations", "Interpolation disabled; compact slates use variable frame durations"])
        if runner.cancel.is_set():
            raise Cancelled("Отменено")

        part.replace(target)
        runner.emit(dict(index=i, stage="complete", path=str(target), progress=1))
        return target, report


def run_batch(source, output: Path, cfg: Settings, emit=lambda event: None,
              cancel: threading.Event | None = None) -> dict:
    """One global worker pool, scheduled by variant first for fairness across files."""
    cfg.validate()
    # Accept explicit CPU selections from older CLI settings as two-pass exports.
    if cfg.encoder == 'libx265' or cfg.mode == 'quality':
        cfg = replace(cfg, mode='quality', encoder='libx265')
    cancel = cancel or threading.Event()
    runner = Runner(cancel, emit)
    sources = [Path(source)] if isinstance(source,(str,Path)) else list(map(Path,source))
    if not sources:
        raise ExportError("Выберите хотя бы одно видео.")
    enc = choose_encoder(cfg, runner)
    metal_worker = None
    if enc == 'hevc_videotoolbox' and cfg.mac_gpu and platform.system() == 'Darwin':
        from .mac_gpu import build_worker
        metal_worker = build_worker()
        emit(dict(stage='backend',backend='Metal GPU + hardware HEVC'))
    output.mkdir(parents=True, exist_ok=True)
    summary = dict(folder=str(output), encoder=enc, settings=asdict(cfg), completed=[],
                   failed=[], cancelled=False, reports={})
    jobs = []
    used = set()
    for number, path in enumerate(sources):
        if cancel.is_set():
            raise Cancelled("Отменено")
        name = path.stem if path.stem not in ('','.','..') else 'Video'
        base = name
        suffix = 2
        while name.casefold() in used:
            name = f'{base} ({suffix})'
            suffix += 1
        used.add(name.casefold())
        folder = output/name
        if len(sources)==1:
            summary['folder']=str(folder)
        try:
            media,_ = probe(path)
            local_cfg = replace(cfg,seed=source_seed(cfg.seed,number))
            recipes = [recipe(media,local_cfg,i+1) for i in range(cfg.variants)]
            folder.mkdir(exist_ok=True)
            jobs.append((number,media,recipes,folder,digest(path)))
        except Exception as exc:
            summary['failed'].append(dict(source=str(path),error=str(exc)))
            emit(dict(source=number,stage='source_failed',error=str(exc)))
    if not jobs:
        return summary

    def execute(job, variant):
        number,media,recipes,folder,source_hash = job
        if cancel.is_set():
            raise Cancelled('Отменено')
        local = Runner(cancel,lambda e: emit(dict(e,source=number)))
        seq = variant+1
        while True:
            target = folder/f'{folder.name}_{seq:03d}.mp4'
            lock = output/f'.{target.name}.lock'
            try:
                lock.touch(exist_ok=False)
            except FileExistsError:
                seq += 1
                continue
            if not target.exists():
                break
            lock.unlink()
            seq += 1
        try:
            return render(media,cfg,recipes[variant],enc,target,local,source_hash,metal_worker,shared_music)
        finally:
            lock.unlink(missing_ok=True)
            with runner.records_lock:
                runner.records.extend(dict(r,source=number) for r in local.records)

    total = len(jobs)*cfg.variants
    cfg = replace(cfg, workers=min(cfg.workers or total, total))
    with tempfile.TemporaryDirectory(prefix='.assets-',dir=output) as asset_dir, ThreadPoolExecutor(max_workers=cfg.workers) as pool:
        shared_music = None
        if cfg.extend:
            shared_music = Path(asset_dir)/'music.wav'
            prepare_music(Path(cfg.music),shared_music,runner)
        futures = {pool.submit(execute,job,n):(job[0],n+1) for n in range(cfg.variants) for job in jobs}
        for future in as_completed(futures):
            number,i = futures[future]
            try:
                path,report=future.result()
                summary['completed'].append(str(path))
                summary['reports'][str(path)]=report
            except Cancelled:
                summary['cancelled'] = True
            except Exception as exc:
                summary['failed'].append(dict(source=str(sources[number]),index=i,error=str(exc)))
                emit(dict(source=number,index=i, stage="failed", error=str(exc)))
    summary['cancelled'] |= cancel.is_set()
    summary['stage_timings'] = runner.records
    return summary
