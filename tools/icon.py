"""Compile the supplied vector mark to native app icon formats."""
from pathlib import Path
from PySide6.QtCore import QRectF, Qt, QSize
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication
from PIL import Image

app=QApplication([])
base=Path('unicalisator/assets')
logo=QSvgRenderer(str(base/'airleads_logo.svg'))
assert logo.isValid()
canvas=QImage(1024,1024,QImage.Format_ARGB32_Premultiplied)
canvas.fill(Qt.transparent)
paint=QPainter(canvas)
paint.setRenderHint(QPainter.Antialiasing)
paint.setPen(Qt.NoPen)
paint.setBrush(QColor('#121316'))
paint.drawRoundedRect(QRectF(48,48,928,928),207,207)
logo.render(paint,QRectF(161,240,702,702*771/1049))
paint.end()
canvas.save(str(base/'icon.png'))
im=Image.open(base/'icon.png')
im.save(base/'icon.ico',sizes=[(v,v) for v in (16,32,48,64,128,256)])
ic=Path('build/Studio.iconset')
ic.mkdir(exist_ok=True)
for v in (16,32,128,256,512):
    for ratio in (1,2):
        im.resize((v*ratio,v*ratio),Image.Resampling.LANCZOS).save(ic/f"icon_{v}x{v}{'@2x' if ratio==2 else ''}.png")
