# AIWA Uniquifier 1.5.5

![Screenshot_v1.4.0](preview.png)

Локальный пакетный экспорт видео в MP4 HEVC с AAC для macOS на Apple Silicon и Windows x64. [Инструкция для команды](docs/running.md).

Целевой размер файла можно выбрать от 10 до 200 МБ и [сохранить настройки в пресет](docs/running.md#пресеты). При следующем запуске откроется последний выбранный пресет.

По умолчанию все варианты обрабатываются параллельно. Для речевых роликов доступен [экономный режим моно](docs/running.md#звук-и-размер-файла).

В [быстром режиме](docs/running.md#режимы-экспорта) приложение подбирает качество для Apple VideoToolbox или NVIDIA NVENC с учётом размера заставки. В режиме «Качество» видео кодируется в два прохода с помощью x265. Статичная заставка автоматически кодируется с частотой 2 FPS. На Windows можно [сравнить NVENC и x265](docs/running.md#сравнение-nvenc-на-windows).

## Скачать приложение

Откройте [последний релиз](https://github.com/MAMOED16/aiwa-uniquifier/releases/latest) и выберите ZIP для своей системы в разделе **Assets**.

| Система | Архив версии 1.5.5 |
|---|---|
| macOS на Apple Silicon | [Скачать для Mac](https://github.com/MAMOED16/aiwa-uniquifier/releases/download/v1.5.5/AIWA-Uniquifier-1.5.5-macOS-arm64.zip) |
| Windows x64 | [Скачать для Windows](https://github.com/MAMOED16/aiwa-uniquifier/releases/download/v1.5.5/AIWA-Uniquifier-1.5.5-Windows-x64.zip) |

Распакуйте архив целиком. На Mac перенесите приложение в «Программы». На Windows запустите `AIWA Uniquifier.exe`, оставив папку `runtime` рядом. Подробности установки и статус проверки сборок доступны в [инструкции](docs/running.md#установка).

## Разработка

В окружении Python 3.11+ установите проект и зависимости. Для запуска из исходников нужны FFmpeg и ffprobe в PATH, для нативного Mac-модуля нужны Apple Command Line Tools.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[desktop,build]'
.venv/bin/python -m unicalisator.desktop
.venv/bin/python -m unittest discover -s tests -v
```

Консоль поддерживает несколько исходников. Дополнительные настройки можно указать в JSON через `--settings`. Служебные отчёты доступны из возвращаемого значения Python API в памяти.

```sh
.venv/bin/python -m unicalisator.cli a.mp4 b.mp4 --output outputs --variants 1 --workers 3 --target-mb 100 --fps 60
```

## Сборка на Mac

После локальной сборки архивы появятся в `dist/`. Для запуска из исходников на Mac доступен `Start AIWA Uniquifier.command`.

```sh
.venv/bin/python tools/build_mac.py
.venv/bin/python tools/build_windows.py
```

Для Mac PyInstaller включает Swift-модуль, FFmpeg и зависимые библиотеки. Приложение имеет локальную подпись. Для проверки автономного пакета без системных кодировщиков выполните следующую команду.

```sh
env PATH=/usr/bin:/bin QT_QPA_PLATFORM=offscreen "dist/AIWA Uniquifier.app/Contents/MacOS/AIWA Uniquifier" --self-test
```

Сценарий Windows получает встраиваемый Python x64, колёса PySide6 и FFmpeg, затем компилирует графический загрузчик через Zig. Проверка архива не заменяет запуск на Windows. Для автономного теста на этой платформе из распакованной папки выполните `runtime\\python.exe -B -m unicalisator.desktop --self-test`.

Профили устройств выбраны по [мировой десятке Counterpoint за 2025 год](https://counterpointresearch.com/en/insights/iphone-16-worlds-best-selling-smartphone-in-2025-apple-takes-7-spots-in-top-10-models) и [таблице моделей](https://tweakers.net/nieuws/244160/top-tien-van-bestverkochte-telefoons-van-2025-bevat-zeven-iphones.html). Изменение тегов не гарантирует результат модерации.
