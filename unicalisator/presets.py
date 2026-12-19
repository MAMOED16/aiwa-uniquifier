"""Named desktop presets. Only the controls listed below belong to a preset."""
import json
from uuid import uuid4

from PySide6.QtCore import Qt, QSettings, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QComboBox, QPushButton, QMenu, QMessageBox,
    QInputDialog, QLineEdit, QCheckBox, QSizePolicy, QStyle, QStyleOptionComboBox, QStylePainter,
)
from .range_slider import ColorRange

DEFAULT = 'По умолчанию'
GROUP = 'presets/v1'
ACTIVE = GROUP + '/active'
ITEMS = GROUP + '/items'


def read_control(widget):
    if isinstance(widget, QComboBox):
        return widget.currentData()
    if isinstance(widget, QCheckBox):
        return widget.isChecked()
    if isinstance(widget, QLineEdit):
        return widget.text().strip()
    if isinstance(widget, ColorRange):
        return list(widget.values())
    return widget.value()


def valid_value(widget, value):
    if isinstance(widget, QComboBox):
        return type(value) is type(widget.currentData()) and widget.findData(value) >= 0
    if isinstance(widget, QCheckBox):
        return type(value) is bool
    if isinstance(widget, QLineEdit):
        return isinstance(value, str) and '\0' not in value and len(value) <= widget.maxLength()
    if isinstance(widget, ColorRange):
        return (isinstance(value, list) and len(value) == 2
                and all(type(v) is int for v in value) and -30 <= value[0] <= value[1] <= 30)
    return type(value) is int and widget.minimum() <= value <= widget.maximum()


def write_control(widget, value):
    if isinstance(widget, QComboBox):
        widget.setCurrentIndex(widget.findData(value))
    elif isinstance(widget, QCheckBox):
        widget.setChecked(value)
    elif isinstance(widget, QLineEdit):
        widget.setText(value)
    elif isinstance(widget, ColorRange):
        widget.setValues(*value)
    else:
        widget.setValue(value)


class PresetCombo(QComboBox):
    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        rect = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.ElideRight, rect.width() - 4)
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class PresetBar(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.prefs = window.prefs
        self.controls = {key: getattr(window, key) for key in (
            'count', 'workers', 'resolution', 'size_mb', 'mode', 'speech_mono', 'fps', 'speed', 'device',
            'black', 'blur_on', 'blur', 'blend', 'opacity', 'extend', 'dmin', 'dmax', 'pitch')}
        self.controls.update(window.grade)
        # Store the built-in track as the symbolic name shown by FileField.
        self.controls.update({key: getattr(window, key).edit for key in ('music', 'image', 'overlay')})
        self.defaults = self.snapshot()
        self.items = {'': (DEFAULT, self.defaults)}
        self.active = ''
        self.loading = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        layout.addWidget(QLabel('Пресет'))
        self.combo = PresetCombo()
        self.combo.setAccessibleName('Пресет настроек')
        self.combo.setMinimumWidth(150)
        self.combo.setMaximumWidth(220)
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(19)
        self.combo.activated.connect(self.select)
        layout.addWidget(self.combo)
        self.save = QPushButton('Сохранить')
        self.save.clicked.connect(self.save_current)
        layout.addWidget(self.save)
        self.more = QPushButton('•••')
        self.more.setObjectName('presetMenu')
        self.more.setFixedWidth(35)
        self.more.setAccessibleName('Действия с пресетом')
        self.more.setToolTip('Действия с пресетом')
        layout.addWidget(self.more)
        for button in (self.save, self.more):
            button.setCursor(Qt.PointingHandCursor)
        menu = QMenu(self.more)
        menu.addAction('Сохранить как…', self.save_as)
        self.rename_action = menu.addAction('Переименовать…', self.rename)
        self.revert_action = menu.addAction('Отменить изменения', self.restore)
        menu.addSeparator()
        self.delete_action = menu.addAction('Удалить пресет…', self.delete)
        self.more.setMenu(menu)
        for widget in self.controls.values():
            if isinstance(widget, QComboBox):
                signal = widget.currentIndexChanged
            elif isinstance(widget, QCheckBox):
                signal = widget.toggled
            elif isinstance(widget, QLineEdit):
                signal = widget.textChanged
            elif isinstance(widget, ColorRange):
                signal = widget.changed
            else:
                signal = widget.valueChanged
            signal.connect(self.changed)
        self.load()

    def snapshot(self):
        return {key: read_control(widget) for key, widget in self.controls.items()}

    def load(self):
        self.prefs.beginGroup(ITEMS)
        try:
            for uid in self.prefs.childKeys():
                try:
                    record = json.loads(self.prefs.value(uid))
                    name, values = record['name'], record['values']
                    if not isinstance(name, str) or not name.strip() or not isinstance(values, dict):
                        continue
                    data = {key: values.get(key, default) for key, default in self.defaults.items()}
                    if 'mode' not in values and values.get('encoder') == 'libx265':
                        data['mode'] = 'quality'
                    if all(valid_value(self.controls[key], value) for key, value in data.items()):
                        self.items[uid] = (name, data)
                except (TypeError, KeyError, ValueError):
                    continue
        finally:
            self.prefs.endGroup()
        last = self.prefs.value(ACTIVE, '')
        self.active = last if isinstance(last, str) and last in self.items else ''
        self.rebuild()
        if self.active:
            self.restore()

    def rebuild(self):
        self.combo.clear()
        for uid in sorted(self.items, key=lambda k: (bool(k), self.items[k][0].casefold())):
            name = self.items[uid][0]
            self.combo.addItem(name, uid)
            self.combo.setItemData(self.combo.count()-1, name, Qt.ToolTipRole)
        self.combo.setCurrentIndex(self.combo.findData(self.active))
        self.changed()

    def changed(self, *_):
        if self.loading:
            return
        name, saved = self.items[self.active]
        values = self.snapshot()
        self.dirty = saved != values
        index = self.combo.findData(self.active)
        self.combo.setItemText(index, ('* ' if self.dirty else '') + name)
        self.combo.setToolTip(name + (' — есть несохранённые изменения' if self.dirty else ''))
        self.save.setEnabled(not self.active or self.dirty)
        self.save.setToolTip('Обновить выбранный пресет' if self.active else 'Сохранить как новый пресет')
        self.rename_action.setEnabled(bool(self.active))
        self.delete_action.setEnabled(bool(self.active))
        self.revert_action.setEnabled(self.dirty)

    def confirm(self, title, text, action):
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(text)
        accept = dialog.addButton(action, QMessageBox.AcceptRole)
        cancel = dialog.addButton('Отмена', QMessageBox.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        return dialog.clickedButton() == accept

    def select(self, index):
        uid = self.combo.itemData(index)
        if uid not in self.items or uid == self.active:
            return
        if self.dirty and not self.confirm('Сменить пресет?',
                'Текущие изменения не сохранены. Переключиться без сохранения?', 'Переключиться'):
            self.combo.setCurrentIndex(self.combo.findData(self.active))
            return
        self.active = uid
        self.prefs.setValue(ACTIVE, uid)
        self.sync()
        self.restore()
        self.rebuild()

    def restore(self):
        self.loading = True
        try:
            for key, value in self.items[self.active][1].items():
                widget = self.controls[key]
                # A programmatic range change must not switch the preview to an endpoint.
                if isinstance(widget, ColorRange):
                    with QSignalBlocker(widget):
                        write_control(widget, value)
                else:
                    write_control(widget, value)
            self.window.sample.setCurrentIndex(self.window.sample.findText('Вариант 1'))
        finally:
            self.loading = False
        self.changed()
        self.window.update_total()
        self.window.refresh()

    def ask_name(self, rename=False):
        dialog = QInputDialog(self)
        dialog.setWindowTitle('Переименовать пресет' if rename else 'Сохранить пресет')
        dialog.setLabelText('Название пресета')
        dialog.setOkButtonText('Переименовать' if rename else 'Сохранить')
        dialog.setCancelButtonText('Отмена')
        dialog.setTextValue(self.items[self.active][0] if rename else '')
        field = dialog.findChild(QLineEdit)
        field.setMaxLength(64)
        field.setMinimumWidth(320)
        while dialog.exec():
            name = dialog.textValue().strip()
            if not name:
                dialog.setLabelText('Введите название пресета')
            elif any(name.casefold() == item[0].casefold() for uid, item in self.items.items()
                     if not rename or uid != self.active):
                dialog.setLabelText('Это название уже занято. Введите другое.')
            else:
                return name

    def sync(self):
        self.prefs.sync()
        if self.prefs.status() != QSettings.NoError:
            QMessageBox.warning(self, 'Пресеты', 'Не удалось записать настройки пользователя.')
            return False
        return True

    def store(self, uid, name, values):
        record = json.dumps(dict(name=name, values=values), ensure_ascii=False)
        self.prefs.setValue(f'{ITEMS}/{uid}', record)
        self.prefs.setValue(ACTIVE, uid)
        if not self.sync():
            return
        self.items[uid] = (name, values)
        self.active = uid
        self.rebuild()

    def save_current(self):
        if not self.active:
            self.save_as()
        else:
            self.store(self.active, self.items[self.active][0], self.snapshot())

    def save_as(self):
        name = self.ask_name()
        if name:
            self.store(uuid4().hex, name, self.snapshot())

    def rename(self):
        name = self.ask_name(rename=True)
        if name:
            self.store(self.active, name, self.items[self.active][1])

    def delete(self):
        name = self.items[self.active][0]
        if not self.active or not self.confirm('Удалить пресет?',
                f'Удалить «{name}» и вернуть настройки по умолчанию?', 'Удалить'):
            return
        self.prefs.remove(f'{ITEMS}/{self.active}')
        self.prefs.remove(ACTIVE)
        if self.sync():
            del self.items[self.active]
            self.active = ''
            self.rebuild()
            self.restore()
