"""Two independently editable endpoints, including a fixed (collapsed) range."""
from PySide6.QtCore import Qt, Signal, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QIntValidator
from PySide6.QtWidgets import QWidget, QLineEdit, QLabel, QVBoxLayout, QHBoxLayout


class Track(QWidget):
    changed = Signal(int, int)

    def __init__(self, title):
        super().__init__()
        self.setFixedHeight(24)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(title)
        self.setCursor(Qt.PointingHandCursor)
        self.low = self.high = 0
        self.active = 0
        self.dragging = False
        self.offset = 0
        self.setToolTip('Стрелки меняют границу, пробел переключает маркер')

    def position(self, value, endpoint):
        return 9 + 15*endpoint + (self.width()-33)*(value+30)/60

    def paintEvent(self,event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#36383e'))
        p.drawRoundedRect(QRectF(9,10,self.width()-18,4),2,2)
        a,b = self.position(self.low,0),self.position(self.high,1)
        p.setBrush(QColor('#04ff00'))
        p.drawRoundedRect(QRectF(a,10,b-a,4),2,2)
        p.setBrush(QColor('#82848a'))
        p.drawRoundedRect(QRectF(self.width()/2-1,6,2,12),1,1)
        for i in (1-self.active,self.active):
            x = (a,b)[i]
            p.setPen(QPen(QColor('#121316'),1.5))
            p.setBrush(QColor('#04ff00' if i==self.active and self.hasFocus() else '#f5f6f7'))
            p.drawEllipse(QPointF(x,12),7.5,7.5)
        p.end()

    def moveHandle(self,value):
        value = min(30,max(-30,value))
        if self.active == 0:
            self.low = min(self.high,value)
        else:
            self.high = max(self.low,value)
        self.changed.emit(self.low,self.high)
        self.update()

    def mousePressEvent(self,event):
        if event.button()!=Qt.LeftButton: return
        x=event.position().x()
        a,b=self.position(self.low,0),self.position(self.high,1)
        self.active=int(x >= (a+b)/2)
        offset=x-(a,b)[self.active]
        self.offset=offset if abs(offset)<=7 else 0
        self.dragging=True
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self,event):
        if not self.dragging: return
        x=event.position().x()-self.offset
        self.moveHandle(round((x-9-15*self.active)*60/(self.width()-33)-30))

    def mouseReleaseEvent(self,event):
        self.dragging=False

    def keyPressEvent(self,event):
        key=event.key()
        if key==Qt.Key_Space:
            self.active=1-self.active
            self.update()
        elif key in (Qt.Key_Left,Qt.Key_Down,Qt.Key_Right,Qt.Key_Up):
            self.moveHandle((self.low,self.high)[self.active]+(1 if key in (Qt.Key_Right,Qt.Key_Up) else -1))
        else:
            super().keyPressEvent(event)


class ColorRange(QWidget):
    changed = Signal(int)

    def __init__(self,title,defaults):
        super().__init__()
        self.track=Track(title)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(3)
        line=QHBoxLayout()
        line.setSpacing(6)
        layout.addLayout(line)
        line.addWidget(QLabel(title))
        line.addStretch()
        self.fields=[]
        for i,name in enumerate(('минимум','максимум')):
            if i: line.addWidget(QLabel('—'))
            field=QLineEdit()
            field.setAccessibleName(f'{title}, {name}')
            field.setValidator(QIntValidator(-30,30,field))
            field.setAlignment(Qt.AlignCenter)
            field.setFixedSize(47,27)
            field.setObjectName('endpoint')
            field.editingFinished.connect(lambda idx=i:self.edit(idx))
            self.fields.append(field)
            line.addWidget(field)
        layout.addWidget(self.track)
        self.track.changed.connect(self.sync)
        self.setValues(*defaults)

    def edit(self,index):
        field=self.fields[index]
        if field.hasAcceptableInput():
            value=field.validator().locale().toInt(field.text())[0]
            if value!=self.values()[index]:
                self.track.active=index
                self.track.moveHandle(value)
        self.sync(*self.values(),notify=False)

    def setValues(self,low,high):
        self.track.low,self.track.high=low,high
        self.sync(low,high)
        self.track.update()

    def sync(self,low,high,notify=True):
        for field,value in zip(self.fields,(low,high)):
            field.blockSignals(True)
            field.setText(f"{value:+}" if value else "0")
            field.blockSignals(False)
        if notify: self.changed.emit(self.track.active)

    def values(self):
        return self.track.low,self.track.high
