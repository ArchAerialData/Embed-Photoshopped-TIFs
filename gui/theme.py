"""PointCloud DEM QA Qt controls with the AALLC GUI Template color palette."""

COLORS = {"ok": "#54d9a6", "warn": "#ffbf62", "error": "#ff8888", "info": "#94bfff",
          "repair": "#70e5c2"}

DARK_THEME = """
QWidget {
    background: transparent;
    color: #f2f4f8;
    font-family: "Segoe UI";
    font-size: 14px;
}
QMainWindow, QMessageBox, QDialog { background: #12151a; }
QLabel#step { background: #20365a; border: 1px solid #385482; border-radius: 15px; color: #bcd7ff; font-weight: 600; }
QLabel#guideText { color: #bfccdc; }
QPushButton#guide { background: #20314b; color: #c9deff; border-color: #3a557b; padding: 7px 13px; }
QPushButton#guide:hover { background: #2b4467; }
QFrame#header { background: #191e25; border-bottom: 1px solid #303844; }
QFrame#panel { background: #1f2329; border: 1px solid #353c46; border-radius: 11px; }
QLabel#brand { font-size: 21px; font-weight: 600; }
QLabel#heading { font-size: 17px; font-weight: 600; }
QLabel#field { font-weight: 600; }
QLabel#hint { color: #aebac9; font-size: 13px; }
QLabel#repairTip { color: #ff8888; font-size: 13px; font-weight: 600; }
QLabel#status { font-weight: 600; }
QLabel#preview { background: #14191f; border: 1px dashed #414c5b; border-radius: 7px; color: #aebac9; }
QLineEdit, QPlainTextEdit {
    background: #111418;
    border: 1px solid #404957;
    border-radius: 6px;
    padding: 9px 10px;
    color: #f2f4f8;
    selection-background-color: #314dec;
}
QLineEdit:focus, QPlainTextEdit:focus { border-color: #79aaff; }
QPlainTextEdit { font-size: 14px; padding: 9px; }
QPushButton {
    background: #303844;
    border: 1px solid #475262;
    border-radius: 6px;
    padding: 9px 16px;
    color: #f2f4f8;
    font-weight: 600;
}
QPushButton:hover { background: #3d495a; }
QPushButton#quiet { background: transparent; border-color: transparent; color: #adcaff; padding: 5px 8px; }
QPushButton#quiet:hover { background: #303844; }
QPushButton#primary { background: #314dec; border-color: #516aff; color: white; }
QPushButton#primary:hover { background: #405bf0; }
QPushButton#processButton { background: #137557; border-color: #21956e; color: white; }
QPushButton#processButton:hover { background: #168662; }
QPushButton#caution { background: #ffbf62; color: #25190a; border-color: #ffd493; }
QPushButton#caution:hover { background: #ffd08c; }
QPushButton:focus { border: 1px solid #a9c9f4; }
QPushButton:pressed { padding-top: 10px; padding-bottom: 8px; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#processButton:disabled {
    background: #242a32; color: #8995a5; border-color: #333c47;
}
QProgressBar { background: #343d49; border: none; border-radius: 2px; }
QProgressBar::chunk { background: #6997ff; border-radius: 2px; }
QScrollBar:vertical { background: #15191f; width: 11px; }
QScrollBar::handle:vertical { background: #485566; min-height: 28px; border-radius: 5px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { background: #252d37; padding: 6px; border: 1px solid #465367; }
"""
