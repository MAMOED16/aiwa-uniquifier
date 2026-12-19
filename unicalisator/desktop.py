import sys
import secrets
from dataclasses import replace
import threading
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal, QUrl, QSettings, QTimer, QThreadPool, QRunnable, QObject, QSize
from PySide6.QtGui import QDesktopServices, QPixmap, QIcon, QColor, QPalette, QFontDatabase, QFont
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
    QPushButton, QFileDialog, QSpinBox, QComboBox, QCheckBox, QLabel, QProgressBar,
    QMessageBox, QTabWidget, QSlider, QListWidget, QListWidgetItem, QScrollArea, QSizePolicy,
    QStyledItemDelegate)
from .core import Settings, run_batch, Cancelled, dimensions, COLOR_DEFAULTS, source_seed, ENCODER_NAMES
from .core import MIN_TARGET_MB, MAX_TARGET_MB
from .effects import ROOT, DEVICES, MODES, PIANO
from .preview import first_frame
from .style import STYLE
from .range_slider import ColorRange
from .presets import PresetBar

VIDEO='Видео (*.mp4 *.mov *.mkv *.m4v *.avi *.webm)'
AUDIO='Музыка (*.mp3 *.wav *.flac *.aac *.m4a)'
IMAGE='Изображение (*.jpg *.jpeg *.png *.webp *.bmp)'
ASSETS=ROOT/'assets'


def label(text,style=''):
    w=QLabel(text)
    w.setObjectName(style)
    return w


def button(text,slot,style=''):
    w=QPushButton(text)
    w.setObjectName(style)
    w.clicked.connect(slot)
    w.setCursor(Qt.PointingHandCursor)
    return w


def row(layout,*items):
    line=QHBoxLayout()
    line.setSpacing(10)
    for w in items:
        if w is None: line.addStretch()
        elif isinstance(w,str): line.addWidget(label(w))
        else: line.addWidget(w)
    layout.addLayout(line)
    return line


def spin(low,high,value):
    w=QSpinBox()
    w.setRange(low,high)
    w.setValue(value)
    w.setMinimumWidth(86)
    w.lineEdit().setTextMargins(8,0,0,0)
    return w


def combo(items):
    w=QComboBox()
    for text,value in items: w.addItem(text,value)
    return w


def check(layout,text,initial=True):
    w=QCheckBox(text)
    w.setChecked(initial)
    layout.addWidget(w)
    return w


def slider(layout,title,low,high,value,fmt):
    w=QSlider(Qt.Horizontal)
    w.setAccessibleName(title)
    w.setRange(low,high)
    w.setValue(value)
    badge=label(fmt(value),'value')
    w.valueChanged.connect(lambda v:badge.setText(fmt(v)))
    row(layout,title,None,badge)
    layout.addWidget(w)
    return w


def panel(layout,stretch=0):
    w=QWidget()
    w.setObjectName('panel')
    box=QVBoxLayout(w)
    box.setContentsMargins(20,18,20,18)
    box.setSpacing(12)
    layout.addWidget(w,stretch)
    return box


class SourceDelegate(QStyledItemDelegate):
    def updateEditorGeometry(self,editor,option,index):
        # Position the button in the space reserved by the item's right padding.
        rect=option.rect
        editor.move(rect.right()+1-editor.width()-4,rect.y()+(rect.height()-editor.height())//2)


class FileField(QWidget):
    def __init__(self,title,kind,initial=''):
        super().__init__()
        self.kind=kind
        self.title=title
        self.edit=QLineEdit('piano.mp3' if initial==PIANO else initial)
        self.builtin = initial==PIANO
        self.edit.setPlaceholderText('Выберите файл…' if kind else 'Выберите папку…')
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self.edit.setToolTip)
        self.edit.setToolTip(initial)
        self.edit.setCursorPosition(len(initial))
        box=QHBoxLayout(self)
        box.setContentsMargins(0,0,0,0)
        box.addWidget(self.edit,1)
        box.addWidget(button('Выбрать',self.select))

    def select(self):
        path=QFileDialog.getOpenFileName(self,self.title,'',self.kind)[0] if self.kind else QFileDialog.getExistingDirectory(self,self.title,self.text())
        if path: self.edit.setText(path)

    def text(self):
        value=self.edit.text().strip()
        return PIANO if self.builtin and value=='piano.mp3' else value


class Worker(QThread):
    event=Signal(dict)
    done=Signal(dict)
    error=Signal(str)

    def __init__(self,paths,dest,cfg):
        super().__init__()
        self.args=(paths,dest,cfg)
        self.cancel=threading.Event()

    def run(self):
        try: self.done.emit(run_batch(*self.args,self.event.emit,self.cancel))
        except Cancelled: self.done.emit(dict(completed=[],failed=[],cancelled=True,folder=str(self.args[1])))
        except Exception as exc: self.error.emit(str(exc))


class PreviewSignal(QObject):
    ready=Signal(int,object,object)


class FrameTask(QRunnable):
    def __init__(self,token,path,cfg,signal):
        super().__init__()
        self.data=token,path,cfg,signal

    def run(self):
        token,path,cfg,signal=self.data
        try: data,info=first_frame(path,cfg)
        except Exception as exc: data,info=None,str(exc)
        signal.ready.emit(token,data,info)


class Window(QWidget):
    def __init__(self,prefs=None):
        super().__init__()
        self.setObjectName('studio')
        self.setWindowTitle('AIWA Uniquifier')
        self.setWindowIcon(QIcon(str(ASSETS/'icon.png')))
        self.setAcceptDrops(True)
        self.resize(1160,790)
        self.setMinimumSize(940,640)
        self.prefs=prefs if prefs is not None else QSettings('Unicalisator','Desktop')
        self.worker=None
        self.last_folder=None
        self.token=0
        self.batch_seed=secrets.randbits(64)
        self.pool=QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.signal=PreviewSignal(self)
        self.signal.ready.connect(self.show_frame)
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.preview)
        root=QVBoxLayout(self)
        root.setContentsMargins(24,17,24,20)
        root.setSpacing(15)
        mark=label('')
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtGui import QPainter
        logo=QPixmap(156,115)
        logo.fill(Qt.transparent)
        painter=QPainter(logo)
        QSvgRenderer(str(ASSETS/'airleads_logo.svg')).render(painter)
        painter.end()
        logo.setDevicePixelRatio(3)
        mark.setPixmap(logo)
        self.backend=label('MP4   /   HEVC   +   AAC','chip')
        title=label('AIWA Uniquifier','logo')
        title.setContentsMargins(0,4,0,0)
        header=row(root,mark,title,None,self.backend)
        content=QHBoxLayout()
        content.setSpacing(14)
        root.addLayout(content,1)
        left=QVBoxLayout()
        left.setSpacing(14)
        content.addLayout(left,32)
        queue=panel(left,1)
        self.add=button('＋  Добавить',self.select)
        row(queue,label('Исходники','title'),None,self.add)
        self.drop=label('Перетащите видео сюда','drop')
        self.drop.setAlignment(Qt.AlignCenter)
        queue.addWidget(self.drop)
        self.files=QListWidget()
        self.files.setItemDelegate(SourceDelegate(self.files))
        self.files.setResizeMode(QListWidget.Adjust)
        self.files.setMinimumWidth(185)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.setTextElideMode(Qt.ElideRight)
        self.files.currentRowChanged.connect(self.refresh)
        self.files.itemDoubleClicked.connect(lambda it:self.open_path(it.data(Qt.UserRole)))
        queue.addWidget(self.files,1)
        self.clear=button('Очистить все',self.clear_files)
        queue.addWidget(self.clear)
        out=panel(left)
        out.addWidget(label('Папка экспорта','title'))
        self.output=FileField('Папка экспорта',None,self.prefs.value('output',str(Path.home()/'Movies'/'AIWA Uniquifier')))
        self.output.edit.textChanged.connect(self.reset_folder)
        out.addWidget(self.output)
        self.open=button('Открыть папку',self.open_results,'link')
        out.addWidget(self.open)
        middle=panel(content,32)
        self.preview_mode=label('Вариант 1','chip')
        row(middle,label('Первый кадр','title'),None,self.preview_mode)
        self.screen=label('Выберите видео\nдля предпросмотра','screen')
        self.screen.setAlignment(Qt.AlignCenter)
        self.screen.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.screen.setMinimumHeight(150)
        middle.addWidget(self.screen,1)
        self.info=label('Кадр до размытия и чёрной вставки','muted')
        self.info.setWordWrap(True)
        middle.addWidget(self.info)
        self.compare=button('Удерживайте для оригинала',lambda:None)
        self.compare.pressed.connect(self.refresh)
        self.compare.released.connect(self.refresh)
        middle.addWidget(self.compare)
        right=panel(content,46)
        self.tabs=QTabWidget()
        right.addWidget(self.tabs)
        exp=self.page('Экспорт')
        exp.setSpacing(10)
        self.count=spin(1,1000,1)
        self.workers=spin(0,2147483647,Settings.workers)
        self.workers.setSpecialValueText('Все')
        self.workers.setToolTip('«Все» запускает все варианты всех исходников сразу. Для больших партий задайте число.')
        self.count.valueChanged.connect(self.update_total)
        row(exp,'Вариантов на исходник',None,self.count)
        row(exp,'Одновременно',None,self.workers)
        self.resolution=combo([('Как в исходнике',0),('1080 по короткой стороне',1080),('720 по короткой стороне',720)])
        row(exp,'Разрешение',None,self.resolution)
        self.resolution.currentIndexChanged.connect(self.refresh)
        self.size_mb=slider(exp,'Целевой размер',MIN_TARGET_MB,MAX_TARGET_MB,Settings.target_mb,lambda v:f'{v} МБ')
        hint=label('Ориентир для каждого файла. Длинный ролик с музыкой может превысить цель.','muted')
        hint.setWordWrap(True)
        exp.addWidget(hint)
        self.speech_mono=combo([('Стерео · 128 кбит/с',False),('Речь · моно 64 / 32 кбит/с',True)])
        self.speech_mono.setToolTip('В режиме «Речь» основной ролик получает 64 кбит/с, музыка заставки — 32 кбит/с.')
        row(exp,'Звук',None,self.speech_mono)
        self.fps=slider(exp,'Частота кадров',25,90,60,lambda v:f'{v} FPS')
        self.speed=slider(exp,'Изменение скорости',0,10,5,lambda v:f'±{v}%')
        hardware='Apple Q' if sys.platform=='darwin' else 'NVENC CQ'
        self.mode=combo([(f'Быстрый · {hardware}','fast'),('Качество · x265 ×2','quality')])
        self.mode.setToolTip('Быстрый — аппаратное кодирование с подбором качества. Качество — два прохода x265 на CPU, занимает больше времени.')
        self.mode.currentIndexChanged.connect(self.refresh)
        row(exp,'Режим экспорта',None,self.mode)
        self.device=combo([('Случайный смартфон','random')]+[(x,x) for x in DEVICES]+[('Без профиля','none')])
        row(exp,'Метаданные',None,self.device)
        self.device.setToolTip('Записывает выбранную модель и синтетическую дату за последние 7 дней в теги MP4.')
        exp.addStretch()
        color=self.page('Цвет')
        row(color,label('Цветокоррекция','title'),None,button('Сбросить',self.reset_color,'link'))
        self.sample=combo([('Минимум',0),('Середина',.5),('Максимум',1),('Вариант 1',None)])
        self.sample.setCurrentIndex(3)
        self.sample.currentIndexChanged.connect(self.refresh)
        row(color,'Предпросмотр',None,self.sample)
        color.setSpacing(10)
        self.grade={}
        for key,title in [('contrast','Контраст'),('brightness','Яркость'),('saturation','Насыщенность'),('gamma','Гамма'),('warmth','Температура')]:
            control=ColorRange(title,COLOR_DEFAULTS[key])
            color.addWidget(control)
            control.changed.connect(self.bound_changed)
            self.grade[key]=control
        note=label('«Вариант 1» показывает цвет первого экспорта. Минимум и максимум помогают оценить границы диапазонов.','muted')
        note.setWordWrap(True)
        color.addWidget(note)
        color.addStretch()
        fx=self.page('Эффекты')
        self.black=check(fx,'Чёрный кадр в начале и каждые 3–6 секунд')
        self.blur_on=check(fx,'Блюр в начале',False)
        self.blur=slider(fx,'Длительность размытия',1,20,8,lambda v:f'{v/10:.1f} с')
        self.blur.setEnabled(False)
        self.blur_on.toggled.connect(self.blur.setEnabled)
        self.blur_on.setToolTip('Размытие постепенно уменьшается до нуля. Длительность задаётся ниже.')
        fx.addSpacing(10)
        fx.addWidget(label('Наложение изображения','title'))
        self.overlay=FileField('Изображение поверх видео',IMAGE)
        fx.addWidget(self.overlay)
        self.blend=combo([(x.title(),x) for x in MODES])
        row(fx,'Режим',None,self.blend)
        self.opacity=slider(fx,'Непрозрачность',0,100,3,lambda v:f'{v}%')
        self.overlay.edit.textChanged.connect(self.refresh)
        self.opacity.valueChanged.connect(self.refresh)
        self.blend.currentIndexChanged.connect(self.refresh)
        tip=label('Изображение заполнит кадр с обрезкой по центру. Оставьте поле пустым, чтобы отключить слой.','muted')
        tip.setWordWrap(True)
        fx.addWidget(tip)
        fx.addStretch()
        tail=self.page('Заставка')
        self.extend=check(tail,'Добавить заставку с музыкой')
        self.dmin,self.dmax=spin(1,3600,600),spin(1,3600,720)
        row(tail,'Итог, сек',None,self.dmin,'—',self.dmax)
        tail.addWidget(label('Фоновая музыка','title'))
        self.music=FileField('Музыка',AUDIO,PIANO)
        tail.addWidget(self.music)
        self.restore=button('Вернуть встроенную piano.mp3',lambda:self.music.edit.setText('piano.mp3'),'link')
        tail.addWidget(self.restore)
        tail.addWidget(label('Изображение заставки','title'))
        self.image=FileField('Заставка',IMAGE)
        tail.addWidget(self.image)
        tail.addWidget(label('По умолчанию используется тёмный фон.','muted'))
        for w in (self.dmin,self.dmax,self.music,self.image,self.restore): self.extend.toggled.connect(w.setEnabled)
        tail.addSpacing(10)
        self.pitch=slider(tail,'Питч основного звука',0,25,0,lambda v:f'±{v} центов')
        tail.addStretch()
        self.status=label('Добавьте видео для экспорта','muted')
        self.status.setMinimumWidth(360)
        self.progress=QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        root.addWidget(self.progress)
        self.stop=button('Отменить',self.abort)
        self.stop.hide()
        self.start=button('Создать варианты',self.launch,'primary')
        row(root,self.status,None,self.stop,self.start)
        self.presets=PresetBar(self)
        header.insertWidget(3,self.presets)
        self.update_total()

    def page(self,text):
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tabs.addTab(scroll,text)
        w=QWidget()
        scroll.setWidget(w)
        box=QVBoxLayout(w)
        box.setContentsMargins(1,19,8,8)
        box.setSpacing(13)
        return box

    def reset_color(self):
        for key,control in self.grade.items():
            control.setValues(*COLOR_DEFAULTS[key])
        self.sample.setCurrentIndex(3)
        self.refresh()

    def bound_changed(self,endpoint):
        self.sample.setCurrentIndex(endpoint*2)
        self.refresh()

    def paths(self):
        return [Path(self.files.item(i).data(Qt.UserRole)) for i in range(self.files.count())]

    def update_total(self):
        n=self.files.count()
        self.drop.setVisible(n==0)
        self.clear.setEnabled(n>0)
        self.compare.setEnabled(n>0)
        self.start.setEnabled(n>0)
        self.start.setText(f'Экспортировать  ·  {n*self.count.value()}' if n else 'Экспортировать')
        self.status.setText(f'Исходников  {n}     /     На каждый  {self.count.value()}' if n else 'Добавьте видео для экспорта')

    def select(self):
        self.add_paths(QFileDialog.getOpenFileNames(self,'Выберите видео','',VIDEO)[0])

    def add_paths(self,paths):
        known=set(self.paths())
        for raw in paths:
            path=Path(raw).resolve()
            if path in known or path.suffix.lower() not in ('.mp4','.mov','.mkv','.m4v','.avi','.webm') or not path.is_file(): continue
            known.add(path)
            item=QListWidgetItem(path.name)
            item.setData(Qt.UserRole,str(path))
            item.setToolTip(str(path))
            # Restrict the hint to the row height so Qt elides to the viewport width.
            item.setSizeHint(QSize(1,41))
            self.files.addItem(item)
            remove=button('',lambda checked=False,it=item:self.remove_source(it),'trash')
            remove.setIcon(QIcon(str(ASSETS/'trash.svg')))
            remove.setIconSize(QSize(17,17))
            remove.setFixedSize(30,30)
            remove.setFocusPolicy(Qt.NoFocus)
            remove.setToolTip('Убрать из списка')
            remove.setAccessibleName(f'Убрать из списка {path.name}')
            self.files.setItemWidget(item,remove)
        if self.files.currentRow()<0 and self.files.count(): self.files.setCurrentRow(0)
        self.update_total()

    def dragEnterEvent(self,event):
        if self.add.isEnabled() and event.mimeData().hasUrls(): event.acceptProposedAction()

    def dropEvent(self,event):
        if self.add.isEnabled():
            self.add_paths([u.toLocalFile() for u in event.mimeData().urls()])
            event.acceptProposedAction()

    def remove_source(self,item):
        if not self.add.isEnabled(): return
        self.files.takeItem(self.files.row(item))
        self.update_total()
        self.refresh()

    def clear_files(self):
        self.files.clear()
        self.update_total()
        self.refresh()

    def refresh(self,*_):
        self.token+=1
        self.pool.clear()
        self.timer.start(120)

    def preview(self):
        current=self.files.currentItem()
        if current is None:
            self.screen.setText('Выберите видео\nдля предпросмотра')
            self.info.setText('Кадр до размытия и чёрной вставки')
            self.frame=None
            return
        cfg=self.preview_settings()
        self.preview_mode.setText('Оригинал' if self.compare.isDown() else self.sample.currentText())
        self.pool.start(FrameTask(self.token,Path(current.data(Qt.UserRole)),cfg,self.signal))

    def preview_settings(self):
        cfg=self.settings()
        if self.compare.isDown():
            return replace(cfg,color=False,overlay='')
        ratio=self.sample.currentData()
        if ratio is None:
            return replace(cfg,seed=source_seed(cfg.seed,self.files.currentRow()))
        values={}
        for key,control in self.grade.items():
            low,high=control.values()
            values[key]=low+(high-low)*ratio
        return replace(cfg,**values)

    def show_frame(self,token,data,media):
        if token!=self.token: return
        if not data:
            self.frame=None
            self.screen.setText('Кадр недоступен')
            self.info.setText(str(media)[-140:])
            return
        self.frame=QPixmap()
        self.frame.loadFromData(data)
        self.fit()
        w,h=dimensions(media,self.resolution.currentData())
        self.info.setText(f'{w} × {h}   ·   {media.fps:g} FPS   ·   {int(media.duration)//60}:{int(media.duration)%60:02d}')

    def fit(self):
        if getattr(self,'frame',None):
            self.screen.setPixmap(self.frame.scaled(self.screen.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        QTimer.singleShot(0,self.fit)

    def settings(self):
        delta=self.speed.value()/100
        return Settings(seed=self.batch_seed,variants=self.count.value(),workers=self.workers.value(),short_side=self.resolution.currentData(),
            fps=self.fps.value(),target_mb=self.size_mb.value(),speech_mono=self.speech_mono.currentData(),
            speed_min=1-delta,speed_max=1+delta,
            mode=self.mode.currentData(),
            encoder="libx265" if self.mode.currentData()=="quality" else "auto",device=self.device.currentData(),black_frames=self.black.isChecked(),
            extend=self.extend.isChecked(),music=self.music.text(),image=self.image.text() if self.extend.isChecked() else '',
            duration_min=self.dmin.value(),duration_max=self.dmax.value(),pitch_cents=self.pitch.value(),
            blur=self.blur.value()/10 if self.blur_on.isChecked() else 0,overlay=self.overlay.text(),
            blend=self.blend.currentData(),opacity=self.opacity.value(),**{k:v.values() for k,v in self.grade.items()})

    def launch(self):
        try:
            cfg=self.settings()
            cfg.validate()
            if not self.output.text(): raise ValueError('Укажите папку экспорта.')
            paths=self.paths()
            self.prefs.setValue('output',self.output.text())
            self.last_folder=None
            self.values={(n,i):0 for n in range(len(paths)) for i in range(1,cfg.variants+1)}
            for n,path in enumerate(paths): self.files.item(n).setText(path.name)
            self.progress.setValue(0)
            self.backend.setText('Проверка HEVC…')
            self.backend.setToolTip('')
            self.status.setText('Подготовка файлов…')
            self.worker=Worker(paths,Path(self.output.text()).expanduser(),cfg)
            self.worker.event.connect(self.on_event)
            self.worker.done.connect(self.on_done)
            self.worker.error.connect(self.on_error)
            self.worker.finished.connect(self.idle)
            self.set_editable(False)
            self.stop.setEnabled(True)
            self.stop.show()
            self.worker.start()
        except Exception as exc: self.on_error(str(exc))

    def on_event(self,e):
        stage=e['stage']
        if stage=='encoder':
            self.backend.setText('x265 · 2 прохода / HEVC' if e['encoder']=='libx265'
                                 else ENCODER_NAMES[e['encoder']]+'   /   HEVC')
            self.backend.setToolTip('')
        if stage=='rate_control' and e.get('quality') is not None and self.count.value()*self.files.count()==1:
            unit = 'CQ' if 'NVENC' in self.backend.text() else 'Q'
            self.backend.setText(f"{self.backend.text()}   /   {unit}{e['quality']}")
        if stage=='encoder_unavailable':
            self.backend.setText(ENCODER_NAMES[e['encoder']]+' недоступен')
            self.backend.setToolTip(e['error'])
        n,i=e.get('source',0),e.get('index',0)
        names={'x265_analysis':'x265 · проход 1 из 2','audio_analysis':'Анализ звука','audio_normalization':'Нормализация','rendering':'Кодирование',
               'audio_encoding':'Кодирование AAC','audio_assembly':'Сборка звука',
               'quality_probe':'Подбор качества','muxing':'Сборка MP4',
               'validating':'Проверка видео','audio_check':'Проверка звука','peak_check':'Проверка пиков',
               'encoder_probe':'Проверка кодировщика','processing':'Подготовка','overlay':'Подготовка слоя'}
        cpu=self.mode.currentData()=='quality'
        if cpu:
            names['rendering']='x265 · проход 2 из 2'
        if stage=='process_started':
            self.status.setText(f"{names.get(e['phase'],'Обработка')}   ·   {self.files.item(n).text()[:34]}")
        if stage=='source_failed':
            for key in self.values:
                if key[0]==n: self.values[key]=1
        if (n,i) in self.values:
            start,portion={'audio_analysis':(0,.03),'audio_normalization':(.03,.03),
                'audio_encoding':(.06,.04),'x265_analysis':(.22,.25),
                'rendering':(.47,.31) if cpu else (.25,.53),
                'muxing':(.78,.05),'validating':(.83,.16),'audio_check':(.10,.04),'peak_check':(.14,.08),
                'quality_probe':(.22,.03),
                'complete':(1,0),'failed':(1,0)}.get(stage,(0,0))
            self.values[n,i]=max(self.values[n,i],start+portion*e.get('progress',0))
        if stage in ('complete','failed','source_failed'):
            item=self.files.item(n)
            name=Path(item.data(Qt.UserRole)).name
            failed=stage!='complete' or item.text().startswith('! ')
            done=sum(v==1 for (s,_),v in self.values.items() if s==n)
            item.setText(('! ' if failed else '')+f'{done}/{self.count.value()}   '+name)
        self.progress.setValue(round(100*sum(self.values.values())/len(self.values)))

    def on_done(self,result):
        self.last_folder=result['folder']
        state='Остановлено' if result['cancelled'] else 'Завершено'
        self.status.setText(f"{state}   ·   Готово {len(result['completed'])}   ·   Ошибок {len(result['failed'])}")
        if result['failed']:
            def error_summary(entry):
                error=entry['error']
                relevant=[line for line in error.splitlines() if '[hevc_nvenc @' in line]
                return Path(entry.get('source','')).name+'\n'+('\n'.join(relevant)[:1200] or error[-800:])
            reasons='\n\n'.join(map(error_summary,result['failed'][:4]))
            QMessageBox.warning(self,'Ошибки экспорта',reasons)

    def idle(self):
        self.batch_seed=secrets.randbits(64)
        self.refresh()
        self.set_editable(True)
        self.stop.hide()

    def set_editable(self,enabled):
        for w in (self.add,self.clear,self.start,self.tabs,self.output,self.presets): w.setEnabled(enabled)
        for i in range(self.files.count()):
            self.files.itemWidget(self.files.item(i)).setEnabled(enabled)

    def on_error(self,message):
        self.status.setText('Экспорт не выполнен')
        QMessageBox.warning(self,'Ошибка',message)

    def abort(self):
        if self.worker:
            self.worker.cancel.set()
            self.stop.setEnabled(False)
            self.status.setText('Остановка…')

    def reset_folder(self):
        self.last_folder=None

    def open_results(self):
        dest=Path(self.last_folder or self.output.text()).expanduser()
        if dest.is_dir(): self.open_path(str(dest.resolve()))
        else: self.status.setText('Папка появится после запуска экспорта.')

    def open_path(self,path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def closeEvent(self,event):
        if self.worker and self.worker.isRunning():
            self.abort()
            event.ignore()
            self.worker.finished.connect(self.close)
            return
        self.timer.stop()
        self.pool.clear()
        self.pool.waitForDone()
        event.accept()


def application():
    app=QApplication.instance() or QApplication([])
    app.setApplicationName('AIWA Uniquifier')
    app.setApplicationDisplayName('AIWA Uniquifier')
    for font in ASSETS.glob('*.ttf'):
        QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont('Geist',10))
    app.setStyle('Fusion')
    palette=QPalette()
    for role,color in [('Window','#121316'),('WindowText','#eef0f4'),('Base','#0b0c0f'),('Text','#eef0f4'),
                       ('Button','#1d1e22'),('ButtonText','#eef0f4'),('Highlight','#205420'),('HighlightedText','#ffffff')]:
        palette.setColor(getattr(QPalette,role),QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.replace('ASSET_DIR',ASSETS.as_posix()))
    return app


def main():
    app=application()
    if len(sys.argv)==2 and sys.argv[1]=='--self-test':
        from tempfile import TemporaryDirectory
        from .selftest import smoke
        with TemporaryDirectory() as directory:
            window=Window(QSettings(str(Path(directory)/'test.ini'),QSettings.IniFormat))
            window.show()
            return smoke(app,window)
    window=Window()
    window.show()
    return app.exec()


if __name__=='__main__':
    raise SystemExit(main())
