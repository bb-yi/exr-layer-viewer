from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import colorsys
import ctypes
import math
from pathlib import Path
import sys

from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QSlider, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from viewer_model import (
    CHANNELS, COLOR_SOURCES, DATA_MAPPINGS, DISPLAY_VIEWS, EXPOSURE_RANGE, GAMMA_RANGE,
    IMAGE_EXTENSIONS, PREVIEW_MODES, DisplayOptions, ExrInfo, PartInfo, PreviewData,
    format_metadata, list_image_files, natural_key,
)
from windows_taskbar import clear_taskbar_window, register_taskbar_window


APP_NAME = "EXR Layer Viewer"
APP_ID = "EXRLayerViewer.Viewer"
APP_DIR = Path(__file__).resolve().parent
BACKGROUND = "#18191c"
PANEL = "#202124"
TEXT = "#ececf1"
MUTED = "#bebfca"
ACCENT = "#c4baff"
FORMATS = ("全部", *IMAGE_EXTENSIONS)
SORT_KEYS = ("名称", "修改时间", "大小", "类型")
FileStamp = tuple[int, int, int, int, int]


def _file_stamp(path: Path) -> FileStamp:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _check_file_stamp(path: Path, stamp: FileStamp) -> None:
    if _file_stamp(path) != stamp:
        raise RuntimeError(f"文件已更新，请按 F5 刷新: {path.name}")


def _cancel_pending(*requests) -> None:
    for request in requests:
        if request is not None:
            request.cancel()

STYLE = """
QWidget { color: #ececf1; background: #202124; }
QWidget#viewer, QWidget#toolbar, QWidget#statusBar, QWidget#statusBar QLabel,
QWidget#toolbar QLabel { background: #18191c; }
QLabel[muted="true"] { color: #bebfca; }
QLabel[heading="true"] { font-size: 11pt; }
QSplitter, QSplitter::handle { background: #18191c; }
QSplitter::handle:hover { background: #484155; }
QLineEdit, QComboBox, QDoubleSpinBox, QPushButton {
    background: #2a2b30; border: 1px solid transparent; border-radius: 7px; padding: 5px 8px;
}
QLineEdit, QComboBox, QDoubleSpinBox { border-color: #383941; selection-background-color: #4a4168; }
QPushButton:hover { background: #32333b; }
QPushButton:pressed { background: #4a4168; }
QPushButton:checked { background: #3b3453; color: #c4baff; }
QPushButton:checked:hover { background: #4a4168; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: #c4baff; }
QPushButton#primary { background: #5849b3; color: #ffffff; }
QPushButton#primary:hover { background: #6757c7; }
QPushButton[wide="true"] { text-align: left; padding-left: 10px; }
QTreeWidget, QScrollArea, QPlainTextEdit { border: none; }
QTreeWidget::item { height: 25px; padding: 0 4px; }
QTreeWidget::item:hover { background: #2a2b30; }
QTreeWidget::item:selected, QComboBox QAbstractItemView::item:selected { background: #3b3453; color: #c4baff; }
QScrollBar:vertical { border: none; width: 7px; background: #202124; }
QScrollBar::handle:vertical { border-radius: 3px; background: #464651; min-height: 18px; }
QScrollBar::handle:vertical:hover { background: #656475; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSlider::groove:horizontal { height: 4px; background: #383941; border-radius: 2px; }
QSlider::handle:horizontal { background: #c4baff; width: 14px; margin: -5px 0; border-radius: 7px; }
QSlider::handle:horizontal:hover { background: #ffffff; }
QToolTip { color: #ececf1; background: #32333b; border: 1px solid #383941; }
"""


class FolderField(QLineEdit):
    full_path = ""

    def show_path(self, path: Path) -> None:
        self.full_path = str(path)
        self.setToolTip(self.full_path)
        self._update_text()

    def _update_text(self):
        text = self.full_path if self.hasFocus() else self.fontMetrics().elidedText(
            self.full_path, Qt.TextElideMode.ElideLeft, max(1, self.width() - 22)
        )
        self.setText(text)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._update_text()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._update_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.hasFocus():
            self._update_text()


class ImageCanvas(QWidget):
    sampled = pyqtSignal(object)
    zoom_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMouseTracking(True)
        self.image = QImage()
        self.data: PreviewData | None = None
        self.fit_mode = True
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag_start: QPointF | None = None

    def _image_size(self) -> tuple[int, int]:
        if self.data is None:
            return 0, 0
        return self.data.original_width, self.data.original_height

    def set_preview(self, image: QImage, data: PreviewData) -> None:
        new_image = self.data is not data
        self.image = image
        self.data = data
        if new_image or self.fit_mode:
            self.fit(announce=False)
        else:
            self.update()

    def _center(self) -> None:
        w, h = self._image_size()
        self.offset = QPointF((self.width() - w * self.zoom) / 2, (self.height() - h * self.zoom) / 2)
        self.update()

    def fit(self, announce=True) -> None:
        w, h = self._image_size()
        self.fit_mode = True
        if w and h:
            self.zoom = min(max(1, self.width() - 32) / w, max(1, self.height() - 32) / h, 1)
            self._center()
        if announce:
            self.zoom_changed.emit()

    def actual_size(self) -> None:
        self.fit_mode = False
        self.zoom = 1.0
        self._center()
        self.zoom_changed.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(PANEL))
        if not self.image.isNull():
            w, h = self._image_size()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF(self.offset.x(), self.offset.y(), w * self.zoom, h * self.zoom), self.image)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fit_mode:
            self.fit()

    def wheelEvent(self, event):
        if self.image.isNull() or not event.angleDelta().y():
            return
        point = event.position()
        old = self.zoom
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.zoom = max(0.05, min(8.0, old * factor))
        self.offset = point - (point - self.offset) * (self.zoom / old)
        self.fit_mode = False
        self.update()
        self.zoom_changed.emit()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = None
            self.unsetCursor()

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.drag_start is not None:
            self.offset += point - self.drag_start
            self.drag_start = point
            self.update()
        w, h = self._image_size()
        original = (point - self.offset) / self.zoom
        x, y = original.x(), original.y()
        if self.data is not None and 0 <= x < w and 0 <= y < h:
            ix = min(self.image.width() - 1, int(x * self.image.width() / w))
            iy = min(self.image.height() - 1, int(y * self.image.height() / h))
            self.sampled.emit((self.data, int(x), int(y), self.image.pixelColor(ix, iy)))
        else:
            self.sampled.emit(None)

    def leaveEvent(self, event):
        self.sampled.emit(None)
        super().leaveEvent(event)


class Requests(QObject):
    done = pyqtSignal(object, object, object, str)


class Viewer(QWidget):
    def __init__(self, folder: Path, preferred: Path | None = None):
        super().__init__()
        self.setObjectName("viewer")
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(APP_DIR / "viewer.ico")))
        self.resize(1540, 920)
        self.setMinimumSize(1080, 680)
        self.folder = folder
        self.files: list[Path] = []
        self.filtered_files: list[Path] = []
        self.sort_descending = False
        self.requested_path: Path | None = None
        self.info: ExrInfo | None = None
        self.part: PartInfo | None = None
        self.previous_part = "Image"
        self.data: PreviewData | None = None
        self.file_stamp: FileStamp | None = None
        self.cache: OrderedDict[tuple[Path, FileStamp, int], PreviewData] = OrderedDict()
        self.bounded_cache: tuple[int, PreviewData] | None = None
        self.scan_version = 0
        self.open_version = 0
        self.part_version = 0
        self.render_version = 0
        self.scan_future = None
        self.open_future = None
        self.part_future = None
        self.render_future = None
        self.selected_channels = set(CHANNELS)
        self.manual_range = (0.0, 1.0, 0.0, 1.0)
        self.shown_status = "准备就绪"
        self.closing = False
        self.taskbar_window: int | None = None

        self.work = ThreadPoolExecutor(max_workers=2, thread_name_prefix="exr-viewer")
        self.requests = Requests(self)
        self.requests.done.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self.render_timer = QTimer(self, singleShot=True)
        self.render_timer.timeout.connect(self._start_render)
        initial = None
        if preferred is not None and preferred.is_file() and preferred.suffix.lower() in IMAGE_EXTENSIONS:
            initial = self.work.submit(self._load_frame, preferred, "Image", {})
        self._build()
        QApplication.instance().installEventFilter(self)
        self.load_folder(folder, preferred, initial=initial)

    def _button(self, text, action=None, *, toggle=False, wide=False, tip=None) -> QPushButton:
        button = QPushButton(text, checkable=toggle)
        if wide:
            button.setProperty("wide", True)
        if action is not None:
            button.clicked.connect(action)
        if tip:
            button.setToolTip(tip)
        return button

    @staticmethod
    def _label(text="", *, muted=False, heading=False) -> QLabel:
        label = QLabel(text)
        if muted:
            label.setProperty("muted", True)
        if heading:
            label.setProperty("heading", True)
        return label

    @staticmethod
    def _panel() -> tuple[QFrame, QVBoxLayout]:
        panel = QFrame()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 12, 9)
        layout.setSpacing(7)
        return panel, layout

    def _section_title(self, layout, title):
        top = QHBoxLayout()
        top.addWidget(self._label(title, heading=True))
        top.addStretch()
        count = self._label(muted=True)
        top.addWidget(count)
        layout.addLayout(top)
        return count

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 6)
        layout.setSpacing(8)
        toolbar = QWidget(objectName="toolbar")
        commands = QHBoxLayout(toolbar)
        commands.setContentsMargins(2, 0, 2, 0)
        commands.setSpacing(6)
        icon = QLabel()
        icon.setPixmap(self.windowIcon().pixmap(32, 32))
        commands.addWidget(icon)
        browse = self._button("打开目录", self.choose_folder, tip="选择图像目录 (Ctrl+O)")
        browse.setObjectName("primary")
        commands.addWidget(browse)
        self.path_field = FolderField()
        self.path_field.returnPressed.connect(self._enter_folder)
        commands.addWidget(self.path_field, 1)
        self.canvas = ImageCanvas()
        self.canvas.sampled.connect(self._sample)
        self.canvas.zoom_changed.connect(self._zoom_changed)
        for text, callback, tip in (
            ("↻", self.refresh, "刷新文件列表 (F5)"),
            ("←", lambda: self.step(-1), "上一帧 (←)"),
            ("→", lambda: self.step(1), "下一帧 (→)"),
            ("适合窗口", self.canvas.fit, "适合窗口 (F)"),
            ("1:1", self.canvas.actual_size, "原始像素大小 (1)"),
        ):
            commands.addWidget(self._button(text, lambda _checked, run=callback: run(), tip=tip))
        self.zoom_label = self._label("缩放: Fit", muted=True)
        self.zoom_label.setMinimumWidth(78)
        commands.addWidget(self.zoom_label)
        layout.addWidget(toolbar)

        columns = QSplitter()
        columns.setHandleWidth(8)
        columns.setChildrenCollapsible(False)
        columns.addWidget(self._browser())
        stage = QWidget()
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)
        title = QHBoxLayout()
        title.setContentsMargins(14, 9, 14, 9)
        self.image_title = self._label()
        self.image_detail = self._label(muted=True)
        title.addWidget(self.image_title, 1)
        title.addWidget(self.image_detail)
        stage_layout.addLayout(title)
        stage_layout.addWidget(self.canvas, 1)
        columns.addWidget(stage)
        columns.addWidget(self._inspector())
        columns.setStretchFactor(1, 1)
        columns.setSizes([292, 910, 298])
        layout.addWidget(columns, 1)

        footer_widget = QWidget(objectName="statusBar")
        footer = QHBoxLayout(footer_widget)
        footer.setContentsMargins(2, 0, 2, 0)
        self.swatch = QFrame()
        self.swatch.setFixedSize(20, 20)
        self._swatch()
        self.status = self._label(self.shown_status)
        self.stats = self._label(muted=True)
        footer.addWidget(self.swatch)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.stats)
        layout.addWidget(footer_widget)

    @staticmethod
    def _tree(columns=1) -> QTreeWidget:
        tree = QTreeWidget(columnCount=columns, headerHidden=True, rootIsDecorated=False, indentation=0,
                           uniformRowHeights=True, itemsExpandable=False, allColumnsShowFocus=True)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return tree

    def _browser(self) -> QSplitter:
        browser = QSplitter(Qt.Orientation.Vertical)
        browser.setHandleWidth(8)
        browser.setChildrenCollapsible(False)
        browser.setMinimumWidth(250)
        files, layout = self._panel()
        files.setMinimumHeight(160)
        self.file_count = self._section_title(layout, "文件")
        self.search = QLineEdit(placeholderText="搜索文件名")
        self.search.textChanged.connect(self.apply_filter)
        self.search.returnPressed.connect(lambda: self.apply_filter(select_first=True))
        layout.addWidget(self.search)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(5)
        filter_row.addWidget(self._label("格式", muted=True))
        self.format_combo = QComboBox()
        self.format_combo.addItems(FORMATS)
        self.format_combo.currentTextChanged.connect(self.apply_filter)
        filter_row.addWidget(self.format_combo, 1)
        filter_row.addWidget(self._label("排序", muted=True))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(SORT_KEYS)
        self.sort_combo.currentTextChanged.connect(self.apply_filter)
        filter_row.addWidget(self.sort_combo, 1)
        self.direction = self._button("↑", self._toggle_direction, tip="升序 / 降序")
        filter_row.addWidget(self.direction)
        layout.addLayout(filter_row)
        self.file_list = self._tree()
        self.file_list.currentItemChanged.connect(self._selected_file)
        layout.addWidget(self.file_list)
        passes, pass_layout = self._panel()
        passes.setMinimumHeight(105)
        self.pass_count = self._section_title(pass_layout, "Layer / Pass")
        self.pass_list = self._tree(2)
        self.pass_list.header().setStretchLastSection(False)
        self.pass_list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.pass_list.setColumnWidth(1, 72)
        self.pass_list.currentItemChanged.connect(self._selected_pass)
        pass_layout.addWidget(self.pass_list)
        browser.addWidget(files)
        browser.addWidget(passes)
        browser.setSizes([400, 400])
        return browser

    def _choices(self, layout, label, values):
        layout.addWidget(self._label(label, muted=True))
        group = QButtonGroup(self, exclusive=True)
        row = QHBoxLayout()
        row.setSpacing(4)
        for index, value in enumerate(values):
            button = self._button(value, self.schedule_render, toggle=True)
            group.addButton(button, index)
            row.addWidget(button)
        group.button(0).setChecked(True)
        row.addStretch()
        layout.addLayout(row)
        return group

    def _exposure_control(self, layout, title, limits, default):
        row = QHBoxLayout()
        row.addWidget(self._label(title, muted=True))
        row.addStretch()
        field = QDoubleSpinBox()
        field.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        field.setRange(*limits)
        field.setDecimals(2)
        field.setKeyboardTracking(False)
        field.setAlignment(Qt.AlignmentFlag.AlignRight)
        field.setFixedWidth(70)
        field.setValue(default)
        row.addWidget(field)
        layout.addLayout(row)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(round(limits[0] * 100), round(limits[1] * 100))
        slider.setValue(round(default * 100))
        layout.addWidget(slider)

        def from_slider(value):
            with QSignalBlocker(field):
                field.setValue(value / 100)
            self.schedule_render()

        def from_field(value):
            with QSignalBlocker(slider):
                slider.setValue(round(value * 100))
            self.schedule_render()

        slider.valueChanged.connect(from_slider)
        field.valueChanged.connect(from_field)
        return field

    def _collapsible(self, layout, title, body):
        button = self._button(f"▸  {title}", toggle=True, wide=True)
        layout.addWidget(button)
        layout.addWidget(body)
        body.hide()

        def show(visible):
            body.setVisible(visible)
            button.setText(f"{'▾' if visible else '▸'}  {title}")

        button.toggled.connect(show)
        return button

    def _inspector(self):
        region = QScrollArea(widgetResizable=True)
        region.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        region.setMinimumWidth(264)
        right, layout = self._panel()
        region.setWidget(right)
        layout.addWidget(self._label("显示设置", heading=True))
        layout.addWidget(self._label("输入色彩空间", muted=True))
        self.source = QComboBox()
        self.source.addItems(COLOR_SOURCES)
        self.source.currentTextChanged.connect(self.schedule_render)
        layout.addWidget(self.source)
        self.view = self._choices(layout, "视图变换", DISPLAY_VIEWS)
        self.exposure = self._exposure_control(layout, "曝光", EXPOSURE_RANGE, 0)
        self.gamma = self._exposure_control(layout, "Gamma", GAMMA_RANGE, 1)
        channels = self._label("通道", muted=True)
        channels.setToolTip("单击隔离通道，Shift+单击加选或减选")
        layout.addWidget(channels)
        channel_row = QHBoxLayout()
        channel_row.setSpacing(5)
        self.channel_buttons = {}
        for channel in CHANNELS:
            button = self._button(channel, lambda _checked, key=channel: self._channel(key), toggle=True)
            button.setChecked(True)
            self.channel_buttons[channel] = button
            channel_row.addWidget(button, 1)
        layout.addLayout(channel_row)
        self.preview_mode = self._choices(layout, "预览模式", PREVIEW_MODES)
        self.quad = self._button("四分屏预览 RGBA", self.schedule_render, toggle=True, wide=True)
        self.checker = self._button("Alpha 棋盘背景", self.schedule_render, toggle=True, wide=True)
        self.checker.setChecked(True)
        layout.addWidget(self.quad)
        layout.addWidget(self.checker)
        layout.addWidget(self._button("重置显示", self.reset_display))

        mapping = QWidget()
        controls = QVBoxLayout(mapping)
        controls.setContentsMargins(0, 0, 0, 0)
        self.mapping = QComboBox()
        self.mapping.addItems(DATA_MAPPINGS)
        self.mapping.currentTextChanged.connect(self._mapping_changed)
        controls.addWidget(self.mapping)
        self.manual_controls = QWidget()
        fields = QGridLayout(self.manual_controls)
        fields.setContentsMargins(0, 0, 0, 0)
        self.manual_entries = []
        for index, name in enumerate(("输入最小", "输入最大", "输出最小", "输出最大")):
            row, col = divmod(index, 2)
            label = self._label(name, muted=True)
            number = QLineEdit(f"{self.manual_range[index]:g}")
            number.setAlignment(Qt.AlignmentFlag.AlignRight)
            number.setMinimumWidth(42)
            number.editingFinished.connect(self._commit_mapping)
            fields.addWidget(label, row, col * 2)
            fields.addWidget(number, row, col * 2 + 1)
            self.manual_entries.append(number)
        controls.addWidget(self.manual_controls)
        self.manual_controls.hide()
        self.mapping_section = self._collapsible(layout, "数据映射", mapping)
        self.metadata = QPlainTextEdit(readOnly=True)
        self.metadata.setFixedHeight(215)
        self.info_section = self._collapsible(layout, "图像信息", self.metadata)
        layout.addStretch()
        return region

    def _submit(self, operation, callback, valid, error):
        return self._watch(self.work.submit(operation), callback, valid, error)

    def _watch(self, future, callback, valid, error):
        def done(result):
            if not self.closing and not result.cancelled():
                self.requests.done.emit(result, callback, valid, error)

        future.add_done_callback(done)
        return future

    def _receive(self, future, callback, valid, error):
        if self.closing or not valid():
            return
        try:
            value = future.result()
        except Exception as exc:
            message = f"{error}: {exc}"
            self.status.setText(message)
            self.status.setToolTip(message)
            if error == "读取图像失败":
                self.requested_path = None
            return
        callback(value)

    def load_folder(self, folder, preferred=None, *, initial=None, reload=False):
        self.folder = folder
        self.path_field.show_path(folder)
        self.scan_version += 1
        version = self.scan_version
        _cancel_pending(self.scan_future)
        if preferred and preferred.is_file() and preferred.suffix.lower() in IMAGE_EXTENSIONS:
            self.open_image(preferred, initial=initial, reload=reload)
        else:
            self.status.setText("读取目录…")
        self.scan_future = self._submit(
            lambda: list_image_files(folder), self._file_results,
            lambda: version == self.scan_version, "读取目录失败",
        )

    def _file_results(self, paths):
        self.files = paths
        self.apply_filter()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择图像文件夹", str(self.folder))
        if folder:
            self.load_folder(Path(folder))

    def _enter_folder(self):
        folder = Path(self.path_field.text().strip().strip('"')).absolute()
        self.load_folder(folder)
        self.canvas.setFocus()

    def refresh(self):
        self.load_folder(self.folder, self.requested_path, reload=True)

    def _toggle_direction(self):
        self.sort_descending = not self.sort_descending
        self.direction.setText("↓" if self.sort_descending else "↑")
        self.apply_filter()

    def apply_filter(self, *_args, select_first=False):
        text = self.search.text().strip().casefold()
        fmt = self.format_combo.currentText()
        paths = [path for path in self.files if (fmt == FORMATS[0] or path.suffix.lower() == fmt)
                 and text in path.name.casefold()]
        key = self.sort_combo.currentIndex()

        def sort_key(path):
            if key == 3:
                return (path.suffix.lower(), natural_key(path))
            if key in (1, 2):
                try:
                    stat = path.stat()
                    number = stat.st_mtime if key == 1 else stat.st_size
                except OSError:
                    number = 0
                return (number, natural_key(path))
            return natural_key(path)

        paths.sort(key=sort_key, reverse=self.sort_descending)
        self.filtered_files = paths
        with QSignalBlocker(self.file_list):
            self.file_list.clear()
            self.file_list.addTopLevelItems([QTreeWidgetItem([path.name]) for path in paths])
        self.file_count.setText(f"{len(paths)} / {len(self.files)} 项" if text or fmt != FORMATS[0]
                                else f"{len(paths)} 项")
        if paths:
            index = paths.index(self.requested_path) if not select_first and self.requested_path in paths else 0
            item = self.file_list.topLevelItem(index)
            self.file_list.setCurrentItem(item)
            self.file_list.scrollToItem(item)
            if self.data is not None and self.canvas.data is self.data:
                self.status.setText(self.shown_status)
        else:
            self.status.setText("没有文件匹配搜索/筛选条件" if self.files else f"未找到支持的图像: {self.folder}")

    def _selected_file(self, item, _old=None):
        if item is not None:
            self.open_image(self.filtered_files[self.file_list.indexOfTopLevelItem(item)])

    def step(self, offset):
        if self.filtered_files:
            index = self.file_list.indexOfTopLevelItem(self.file_list.currentItem())
            index = max(0, min(len(self.filtered_files) - 1, index + offset))
            item = self.file_list.topLevelItem(index)
            self.file_list.setCurrentItem(item)
            self.file_list.scrollToItem(item)

    @staticmethod
    def _load_frame(path, name, cached):
        from exr_core import inspect_exr, read_part

        stamp = _file_stamp(path)
        info = inspect_exr(path)
        part = next((part for part in info.parts if part.name == name), info.parts[0])
        data = cached.get((stamp, part.index))
        if data is None:
            data = read_part(path, part, 4096)
        _check_file_stamp(path, stamp)
        return info, part, data, stamp

    def open_image(self, path: Path, *, initial=None, reload=False):
        if path == self.requested_path and not reload:
            return
        self.requested_path = path
        self.open_version += 1
        version = self.open_version
        self.part_version += 1
        self.render_version += 1
        self.render_timer.stop()
        _cancel_pending(self.open_future, self.part_future, self.render_future)
        self.file_stamp = None
        self.data = None
        self.info = None
        self.part = None
        self.pass_list.clear()
        self.pass_count.clear()
        self.metadata.clear()
        self.status.setText(f"读取图像: {path.name}")
        if reload:
            for key in tuple(self.cache):
                if key[0] == path:
                    del self.cache[key]
        if initial is None:
            cached = {(stamp, index): data for (source, stamp, index), data in self.cache.items() if source == path}
            initial = self.work.submit(self._load_frame, path, self.previous_part, cached)
        self.open_future = self._watch(initial, self._opened_image, lambda: self.open_version == version, "读取图像失败")

    def _opened_image(self, result):
        info, part, data, self.file_stamp = result
        self.info, self.part = info, part
        self.previous_part = part.name
        items = []
        for entry in info.parts:
            channels = " ".join(channel.rsplit(".", 1)[-1] for channel in entry.channels)
            item = QTreeWidgetItem([entry.name, channels])
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            items.append(item)
        with QSignalBlocker(self.pass_list):
            self.pass_list.addTopLevelItems(items)
            self.pass_list.setCurrentItem(items[info.parts.index(part)])
        self.pass_count.setText(f"{len(items)} 项")
        self.metadata.setPlainText(format_metadata(info, part))
        self._use_data(data)

    def _selected_pass(self, item, _old=None):
        if item is None or self.info is None or self.file_stamp is None:
            return
        path = self.info.path
        stamp = self.file_stamp
        part = self.info.parts[self.pass_list.indexOfTopLevelItem(item)]
        if part is self.part:
            return
        self.part = part
        self.previous_part = part.name
        self.part_version += 1
        version = self.part_version
        self.render_version += 1
        self.render_timer.stop()
        _cancel_pending(self.part_future, self.render_future)
        self.data = None
        self.metadata.setPlainText(format_metadata(self.info, part))
        cached = self.cache.get((path, stamp, part.index))
        self.status.setText(f"解码: {path.name} / {part.name}")

        def read():
            from exr_core import read_part

            _check_file_stamp(path, stamp)
            data = cached if cached is not None else read_part(path, part, 4096)
            _check_file_stamp(path, stamp)
            return data

        self.part_future = self._submit(read, self._use_data, lambda: version == self.part_version, "解码图像 part 失败")

    def _use_data(self, data):
        assert self.file_stamp is not None
        key = (data.path, self.file_stamp, data.part.index)
        self.cache[key] = data
        self.cache.move_to_end(key)
        while len(self.cache) > 3:
            self.cache.popitem(last=False)
        self.data = data
        self.bounded_cache = None
        self.image_title.setText(data.path.name)
        self.image_detail.setText(f"{data.part.name}  ·  {data.original_width} × {data.original_height}")
        self.canvas.fit_mode = True
        self.zoom_label.setText("缩放: Fit")
        self._request_render(0)

    def _channel(self, channel):
        shift = QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        if shift:
            if channel not in self.selected_channels:
                self.selected_channels.add(channel)
            elif len(self.selected_channels) > 1:
                self.selected_channels.remove(channel)
        else:
            self.selected_channels = {channel}
        for key, button in self.channel_buttons.items():
            button.setChecked(key in self.selected_channels)
        self._request_render(0)

    def _mapping_changed(self, mode):
        self.manual_controls.setVisible(mode == "手动范围")
        self.schedule_render()

    def _commit_mapping(self):
        try:
            values = tuple(float(field.text().strip()) for field in self.manual_entries)
        except ValueError:
            values = self.manual_range
        if all(math.isfinite(value) for value in values) and values[1] > values[0]:
            self.manual_range = values
        for field, value in zip(self.manual_entries, self.manual_range):
            field.setText(f"{value:.5g}")
        self.schedule_render()

    def _target_dimension(self, data):
        longest = max(data.original_width, data.original_height)
        if self.canvas.fit_mode:
            target = max(self.canvas.width(), self.canvas.height())
        else:
            target = round(longest * self.canvas.zoom)
        return min(longest, max(1024, target))

    def _display_options(self, target):
        a, b, c, d = self.manual_range
        return DisplayOptions(
            source=self.source.currentText(), view=self.view.checkedButton().text(),
            preview_mode=self.preview_mode.checkedButton().text(),
            channels=tuple(channel for channel in CHANNELS if channel in self.selected_channels),
            data_mapping=self.mapping.currentText(), manual_input_min=a, manual_input_max=b,
            manual_output_min=c, manual_output_max=d, exposure=self.exposure.value(), gamma=self.gamma.value(),
            checkerboard=self.checker.isChecked(), quad=self.quad.isChecked(), max_dimension=target,
        )

    def schedule_render(self, *_args):
        self._request_render(80)

    def _request_render(self, delay):
        if self.data is not None:
            self.render_version += 1
            _cancel_pending(self.render_future)
            self.render_timer.start(delay)

    def _start_render(self):
        data = self.data
        stamp = self.file_stamp
        if data is None or stamp is None:
            return
        target = self._target_dimension(data)
        options, cached = self._display_options(target), self.bounded_cache
        version = self.render_version

        def render():
            from exr_core import bounded_preview, read_part, render_preview

            if cached is not None and cached[0] == target:
                bounded = cached[1]
            elif target > max(data.pixels.shape[:2]):
                # Re-read detail on demand. The normal navigation cache stays bounded at 4096.
                _check_file_stamp(data.path, stamp)
                bounded = read_part(data.path, data.part, target)
                _check_file_stamp(data.path, stamp)
            else:
                bounded = bounded_preview(data, target)
            image, stats = render_preview(bounded, options)
            rgb = image if image.mode == "RGB" else image.convert("RGB")
            copy = QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
            return bounded, copy, stats

        def show(result):
            bounded, image, stats = result
            self.bounded_cache = (target, bounded)
            self.canvas.set_preview(image, data)
            self.stats.setText(stats)
            tag = "四分屏 RGBA  |  " if options.quad else ""
            self.shown_status = f"{data.path.name}  |  {data.part.name}  |  {tag}输入: {options.source}"
            self.status.setText(self.shown_status)
            self.status.setToolTip(self.shown_status)
            self._swatch()

        self.status.setText(f"更新显示: {data.part.name}")
        self.render_future = self._submit(render, show, lambda: version == self.render_version and data is self.data,
                                          "显示变换失败")

    def _zoom_changed(self):
        self.zoom_label.setText("缩放: Fit" if self.canvas.fit_mode else f"缩放: {self.canvas.zoom * 100:.0f}%")
        if self.data is not None and self.canvas.data is self.data:
            target = self._target_dimension(self.data)
            base = max(self.data.pixels.shape[:2])
            if (self.bounded_cache is None or target > self.bounded_cache[0]
                    or target <= base < self.bounded_cache[0]):
                self.schedule_render()

    def _swatch(self, color="#2a2b30"):
        self.swatch.setStyleSheet(f"background:{color}; border:1px solid #383941; border-radius:3px;")

    def _sample(self, sample):
        if sample is None:
            self._swatch()
            if self.canvas.data is self.data and self.canvas.data is not None:
                self.status.setText(self.shown_status)
            return
        data, x, y, color = sample
        r, g, b, _ = color.getRgb()
        normalized = r / 255, g / 255, b / 255
        hsv = colorsys.rgb_to_hsv(*normalized)
        rgb_text = ",".join(f"{value:.3f}" for value in normalized)
        hsv_text = ",".join(f"{value:.3f}" for value in hsv)
        hsv255 = ",".join(str(round(value * 255)) for value in hsv)
        self._swatch(color.name())
        self.status.setText(f"{data.path.name}  |  {data.part.name}  |  x {x}, y {y}  |  "
                            f"RGB {rgb_text} ({r},{g},{b})  |  HSV {hsv_text} ({hsv255})")

    def reset_display(self):
        self.source.setCurrentIndex(0)
        self.view.button(0).setChecked(True)
        self.preview_mode.button(0).setChecked(True)
        self.selected_channels = set(CHANNELS)
        for button in self.channel_buttons.values():
            button.setChecked(True)
        self.quad.setChecked(False)
        self.checker.setChecked(True)
        self.mapping.setCurrentIndex(0)
        self.manual_range = (0.0, 1.0, 0.0, 1.0)
        for field, value in zip(self.manual_entries, self.manual_range):
            field.setText(f"{value:g}")
        self.exposure.setValue(0.0)
        self.gamma.setValue(1.0)
        self._request_render(0)

    def eventFilter(self, watched, event):
        if not isinstance(watched, QWidget) or (watched is not self and not self.isAncestorOf(watched)):
            return False
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_F5:
                self.refresh()
                return True
            if key == Qt.Key.Key_O and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.choose_folder()
                return True
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QPlainTextEdit, QComboBox, QSlider, QDoubleSpinBox)):
                if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    self.step(-1 if key == Qt.Key.Key_Left else 1)
                    return True
                action = {Qt.Key.Key_F: self.canvas.fit, Qt.Key.Key_1: self.canvas.actual_size,
                          Qt.Key.Key_R: self.reset_display}.get(key)
                if action:
                    action()
                    return True
        return False

    def _windows_appearance(self):
        hwnd = int(self.winId())
        handle = ctypes.c_void_p(hwnd)
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        dark = ctypes.c_int(1)
        set_attribute(handle, 20, ctypes.byref(dark), 4)  # DWMWA_USE_IMMERSIVE_DARK_MODE
        for key, color in ((35, BACKGROUND), (36, TEXT)):
            rgb = ctypes.c_uint32(int.from_bytes(bytes.fromhex(color[1:]), "little"))
            set_attribute(handle, key, ctypes.byref(rgb), 4)
        launcher = APP_DIR / "EXRLayerViewer.exe"
        if launcher.is_file() and register_taskbar_window(hwnd, APP_ID, APP_NAME, launcher):
            self.taskbar_window = hwnd

    def closeEvent(self, event):
        self.closing = True
        self.render_timer.stop()
        self.work.shutdown(wait=False, cancel_futures=True)
        if self.taskbar_window:
            clear_taskbar_window(self.taskbar_window)
        super().closeEvent(event)


def run(folder: Path, preferred: Path | None) -> int:
    application = QApplication([APP_NAME, "-style", "Fusion"])
    application.setFont(QFont("Microsoft YaHei UI", 10))
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, BACKGROUND), (QPalette.ColorRole.Base, PANEL),
                        (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.ButtonText, TEXT),
                        (QPalette.ColorRole.Highlight, "#3b3453"), (QPalette.ColorRole.HighlightedText, ACCENT)):
        palette.setColor(role, QColor(color))
    application.setPalette(palette)
    viewer = Viewer(folder, preferred)
    application.setStyleSheet(STYLE)
    if sys.platform == "win32":
        viewer._windows_appearance()
    viewer.show()
    viewer.activateWindow()
    return application.exec()
