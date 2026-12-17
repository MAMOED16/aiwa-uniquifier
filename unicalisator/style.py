STYLE = """
* { font-family:"Geist";font-size:13px; color:#edf0f5; }
QWidget#studio { background:#0b0c0f; }
QWidget#panel {background:#ed121316; border:1px solid #26272b; border-radius:16px;}
QLabel#logo {font-family:"Sora";font-size:23px;font-weight:700;letter-spacing:-0.5px;}
QLabel#title {font-weight:650;font-size:17px;}
QLabel#muted {color:#a9aaaf;font-size:12px;}
QLabel#value {color:#04ff00;font-weight:600;}
QLabel#chip {color:#04ff00;font-size:11px;font-weight:600;background:#152715;border-radius:7px;padding:5px 9px;}
QLabel#screen {background:#0b0c0f;border-radius:11px;color:#a2a3a9;font-size:13px;}
QLabel#drop {background:#f217181c;border:1px dashed #416a3e;border-radius:12px;color:#04ff00;font-weight:550;padding:12px;}
QPushButton {background:#f61d1e22;color:#e9eef4;border-radius:8px;padding:8px 12px;border:1px solid #33343a;font-weight:550;}
QPushButton:hover { background:#2c2e32;border-color:#525459; }
QPushButton:pressed { background:#16171b; }
QPushButton#primary {background:#04ff00;color:#0b0c0f;border:0;font-size:15px;font-weight:700;padding:13px 22px;border-radius:11px;}
QPushButton#primary:hover {background:#63ff61;}
QPushButton#primary:disabled {background:#1e351d;color:#809680;}
QPushButton#link {background:transparent;border:0;color:#a5a6ac;padding:5px 6px;}
QPushButton#link:hover {color:#04ff00;background:#1d1e22;}
QPushButton#presetMenu {padding:8px 0;}
QPushButton#presetMenu::menu-indicator {image:none;width:0;}
QMenu {background:#17181c;border:1px solid #33343a;padding:5px;}
QMenu::item {padding:7px 15px;border-radius:6px;}
QMenu::item:selected {color:#04ff00;background:#192c19;}
QMenu::item:disabled {color:#737780;}
QMenu::separator {height:1px;background:#33343a;margin:5px;}
QPushButton#trash {background:transparent;border:1px solid transparent;padding:0;border-radius:8px;}
QPushButton#trash:enabled:hover,QPushButton#trash:enabled:pressed {
    icon:url("ASSET_DIR/trash-hover.svg");
    background:rgba(255,138,122,14%);
    border-color:rgba(255,138,122,40%);
}
QPushButton:disabled,QLabel:disabled,QCheckBox:disabled {color:#646d79;}
QLineEdit,QComboBox,QSpinBox {background:#f217181c;border:1px solid #303136;padding:7px 9px;border-radius:8px;min-height:18px;selection-background-color:#235622;}
QComboBox QAbstractItemView {background:#1d1e22;selection-background-color:#234922;color:white;}
QComboBox:disabled,QLineEdit:disabled,QSpinBox:disabled {color:#697583;border-color:#282c33;}
QSpinBox {padding-right:0px;}
QComboBox {padding-right:10px;}
QSpinBox::up-button,QSpinBox::down-button,QComboBox::drop-down {
    subcontrol-origin:border; width:30px; border:0; background:transparent;
}
QSpinBox::up-button {subcontrol-position:top right;}
QSpinBox::down-button {subcontrol-position:bottom right;}
QComboBox::drop-down {subcontrol-position:center right;}
QSpinBox::up-arrow {image:url("ASSET_DIR/up.svg");width:10px;height:6px;top:2px;}
QSpinBox::down-arrow {image:url("ASSET_DIR/down.svg");width:10px;height:6px;bottom:2px;}
QComboBox::down-arrow {image:url("ASSET_DIR/down.svg");width:12px;height:8px;}
QLineEdit#endpoint {padding:0;min-height:0;color:#04ff00;font-weight:600;background:#f61d1e22;border-radius:6px;}
QLineEdit#endpoint:focus {border:1px solid #04ff00;}
QListWidget {border:0;outline:0;background:transparent;}
QListWidget::item {border-radius:9px;padding:0 36px 0 8px;margin:2px 0;color:#c4c5ca;}
QListWidget::item:selected {color:#04ff00;background:#192c19;}
QListWidget::item:hover:!selected {background:#1d1e22;}
QTabWidget::pane {border:0;}
QTabBar::tab {padding:10px 13px;font-weight:550;color:#a2a3a9;border-bottom:2px solid #2b2d32;}
QTabBar::tab:selected {color:#04ff00;border-bottom:2px solid #04ff00;}
QTabBar::tab:hover {color:#ffffff;}
QScrollArea,QScrollArea>QWidget>QWidget {border:0;background:transparent;}
QScrollBar:vertical {background:transparent;width:7px;}
QScrollBar::handle:vertical {background:#464e59;min-height:24px;border-radius:3px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QSlider::groove:horizontal {height:5px;background:#33343a;border-radius:2px;}
QSlider::sub-page:horizontal {background:#04ff00;border-radius:2px;}
QSlider::handle:horizontal {background:#f6f6f6;border:1px solid #04ff00;width:14px;margin:-5px 0;border-radius:7px;}
QSlider::sub-page:horizontal:disabled {background:#46524e;}
QSlider::handle:horizontal:disabled {background:#737f7c;border-color:#737f7c;}
QCheckBox {spacing:9px;min-height:24px;}
QCheckBox::indicator {width:16px;height:16px;border-radius:5px;border:1px solid #5c6472;background:#17181c;}
QCheckBox::indicator:checked {background:#04ff00;image:url("ASSET_DIR/check.svg");border-color:#04ff00;}
QProgressBar {border:0;background:#292b30;border-radius:3px;height:6px;}
QProgressBar::chunk {background:#04ff00;border-radius:3px;}
QToolTip {color:#eef2f6;background:#1d1e22;border:1px solid #464e5b;padding:5px;}
"""
