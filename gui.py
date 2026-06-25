from __future__ import annotations

import os
from pathlib import Path
from threading import Event
from typing import List, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .config import APP_NAME, RuleConfig, load_config_from, load_last_config, save_config_to, save_last_config
from .pdf_processor import process_batch, scan_pdf
from .pdf_rules import PDFInfo, estimate_part_count
from .utils import bytes_to_mb, collect_pdf_files, open_folder


STRATEGY_LABELS = {
    "page_first": "页数优先",
    "size_first": "大小优先",
    "strict": "页数和大小同时满足",
}
STRATEGY_VALUES = {v: k for k, v in STRATEGY_LABELS.items()}

COMPRESSION_LABELS = {
    "none": "不压缩",
    "light": "轻度压缩",
    "medium": "中度压缩",
    "strong": "强压缩",
}
COMPRESSION_VALUES = {v: k for k, v in COMPRESSION_LABELS.items()}


class DropTable(QTableWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        paths = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                paths.append(url.toLocalFile())
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class ProcessWorker(QObject):
    log = Signal(str)
    progress = Signal(int, int)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, infos: List[PDFInfo], output_root: Path, rule: RuleConfig):
        super().__init__()
        self.infos = infos
        self.output_root = output_root
        self.rule = rule
        self.stop_event = Event()

    @Slot()
    def run(self) -> None:
        try:
            result = process_batch(
                self.infos,
                self.output_root,
                self.rule,
                stop_event=self.stop_event,
                log_cb=lambda msg: self.log.emit(msg),
                progress_cb=lambda done, total: self.progress.emit(done, total),
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))

    @Slot()
    def stop(self) -> None:
        self.stop_event.set()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 760)
        self.infos: List[PDFInfo] = []
        self.output_dir: Optional[Path] = None
        self.worker: Optional[ProcessWorker] = None
        self.thread: Optional[QThread] = None
        self.last_result: Optional[dict] = None

        self._build_ui()
        self._load_initial_config()
        self._update_buttons()

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        toolbar = QHBoxLayout()
        self.add_files_btn = QPushButton("添加文件")
        self.add_folder_btn = QPushButton("添加文件夹")
        self.output_btn = QPushButton("选择输出目录")
        self.output_label = QLabel("未选择输出目录")
        self.output_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        toolbar.addWidget(self.add_files_btn)
        toolbar.addWidget(self.add_folder_btn)
        toolbar.addWidget(self.output_btn)
        toolbar.addWidget(self.output_label, 1)
        layout.addLayout(toolbar)

        layout.addWidget(self._build_rules_group())

        actionbar = QHBoxLayout()
        self.estimate_btn = QPushButton("预估处理")
        self.start_btn = QPushButton("开始处理")
        self.stop_btn = QPushButton("停止处理")
        self.open_output_btn = QPushButton("打开输出目录")
        self.clear_btn = QPushButton("清空列表")
        actionbar.addWidget(self.estimate_btn)
        actionbar.addWidget(self.start_btn)
        actionbar.addWidget(self.stop_btn)
        actionbar.addWidget(self.open_output_btn)
        actionbar.addWidget(self.clear_btn)
        actionbar.addStretch(1)
        layout.addLayout(actionbar)

        self.table = DropTable()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels([
            "文件名",
            "原始路径",
            "页数",
            "文件大小 MB",
            "超出页数",
            "超出大小",
            "预计拆分数量",
            "错误",
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        progress_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        progress_row.addWidget(QLabel("进度"))
        progress_row.addWidget(self.progress, 1)
        layout.addLayout(progress_row)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(140)
        layout.addWidget(QLabel("日志"))
        layout.addWidget(self.log_box)

        self.add_files_btn.clicked.connect(self.add_files)
        self.add_folder_btn.clicked.connect(self.add_folder)
        self.output_btn.clicked.connect(self.select_output_dir)
        self.estimate_btn.clicked.connect(self.estimate)
        self.start_btn.clicked.connect(self.start_processing)
        self.stop_btn.clicked.connect(self.stop_processing)
        self.open_output_btn.clicked.connect(self.open_output)
        self.clear_btn.clicked.connect(self.clear_list)
        self.table.files_dropped.connect(self.add_paths)
        self.save_config_btn.clicked.connect(self.save_config)
        self.load_config_btn.clicked.connect(self.load_config)

    def _build_rules_group(self) -> QGroupBox:
        group = QGroupBox("规则设置")
        grid = QGridLayout(group)

        self.max_pages_spin = QSpinBox()
        self.max_pages_spin.setRange(1, 10000)
        self.max_pages_spin.setValue(200)

        self.max_size_spin = QSpinBox()
        self.max_size_spin.setRange(1, 100000)
        self.max_size_spin.setValue(200)
        self.max_size_spin.setSuffix(" MB")

        self.strategy_combo = QComboBox()
        self.strategy_combo.addItems(list(STRATEGY_VALUES.keys()))

        self.compression_combo = QComboBox()
        self.compression_combo.addItems(list(COMPRESSION_VALUES.keys()))

        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(72, 1200)
        self.dpi_spin.setValue(150)
        self.dpi_spin.setSuffix(" DPI")

        self.keep_bookmarks_check = QCheckBox("保留书签/目录")
        self.keep_bookmarks_check.setChecked(True)
        self.keep_ocr_check = QCheckBox("保留 OCR 文本层")
        self.keep_ocr_check.setChecked(True)

        self.name_template_edit = QLineEdit("{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf")
        self.name_template_edit.setPlaceholderText("{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf")

        self.save_config_btn = QPushButton("保存配置")
        self.load_config_btn = QPushButton("加载配置")

        grid.addWidget(QLabel("最大页数"), 0, 0)
        grid.addWidget(self.max_pages_spin, 0, 1)
        grid.addWidget(QLabel("最大大小"), 0, 2)
        grid.addWidget(self.max_size_spin, 0, 3)
        grid.addWidget(QLabel("处理策略"), 0, 4)
        grid.addWidget(self.strategy_combo, 0, 5)

        grid.addWidget(QLabel("压缩强度"), 1, 0)
        grid.addWidget(self.compression_combo, 1, 1)
        grid.addWidget(QLabel("最小可接受图片 DPI"), 1, 2)
        grid.addWidget(self.dpi_spin, 1, 3)
        grid.addWidget(self.keep_bookmarks_check, 1, 4)
        grid.addWidget(self.keep_ocr_check, 1, 5)

        grid.addWidget(QLabel("命名模板"), 2, 0)
        grid.addWidget(self.name_template_edit, 2, 1, 1, 4)
        grid.addWidget(self.save_config_btn, 2, 5)
        grid.addWidget(self.load_config_btn, 2, 6)
        return group

    def _load_initial_config(self) -> None:
        self.apply_rule_to_ui(load_last_config())

    def current_rule(self) -> RuleConfig:
        return RuleConfig(
            max_pages=self.max_pages_spin.value(),
            max_size_mb=self.max_size_spin.value(),
            strategy=STRATEGY_VALUES.get(self.strategy_combo.currentText(), "page_first"),
            compression_level=COMPRESSION_VALUES.get(self.compression_combo.currentText(), "light"),
            min_dpi=self.dpi_spin.value(),
            keep_bookmarks=self.keep_bookmarks_check.isChecked(),
            keep_ocr_text=self.keep_ocr_check.isChecked(),
            name_template=self.name_template_edit.text().strip() or "{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf",
        ).validate()

    def apply_rule_to_ui(self, rule: RuleConfig) -> None:
        rule.validate()
        self.max_pages_spin.setValue(rule.max_pages)
        self.max_size_spin.setValue(rule.max_size_mb)
        self.strategy_combo.setCurrentText(STRATEGY_LABELS.get(rule.strategy, "页数优先"))
        self.compression_combo.setCurrentText(COMPRESSION_LABELS.get(rule.compression_level, "轻度压缩"))
        self.dpi_spin.setValue(rule.min_dpi)
        self.keep_bookmarks_check.setChecked(rule.keep_bookmarks)
        self.keep_ocr_check.setChecked(rule.keep_ocr_text)
        self.name_template_edit.setText(rule.name_template)

    def log(self, message: str) -> None:
        self.log_box.append(message)
        self.log_box.verticalScrollBar().setValue(self.log_box.verticalScrollBar().maximum())

    def add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "选择 PDF 文件", "", "PDF Files (*.pdf)")
        if files:
            self.add_paths(files)

    def add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含 PDF 的文件夹")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths: List[str]) -> None:
        pdfs = collect_pdf_files(paths)
        if not pdfs:
            QMessageBox.information(self, "未找到 PDF", "没有找到 PDF 文件。")
            return
        existing = {str(info.path.resolve()) for info in self.infos}
        added = 0
        for pdf in pdfs:
            resolved = str(pdf.resolve())
            if resolved in existing:
                continue
            info = scan_pdf(pdf)
            self.infos.append(info)
            existing.add(resolved)
            added += 1
        self.refresh_table()
        self.log(f"已添加 {added} 个 PDF。")
        self._update_buttons()

    def select_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if folder:
            self.output_dir = Path(folder)
            self.output_label.setText(str(self.output_dir))
            self._update_buttons()

    def refresh_table(self) -> None:
        rule = self.current_rule()
        self.table.setRowCount(len(self.infos))
        for row, info in enumerate(self.infos):
            self._set_item(row, 0, info.file_name)
            self._set_item(row, 1, str(info.path))
            self._set_item(row, 2, str(info.page_count) if not info.error else "-")
            self._set_item(row, 3, str(bytes_to_mb(info.size_bytes)))
            self._set_item(row, 4, "是" if (not info.error and info.page_count > rule.max_pages) else "否")
            self._set_item(row, 5, "是" if (not info.error and info.size_bytes > rule.max_size_bytes) else "否")
            self._set_item(row, 6, str(estimate_part_count(info, rule)) if not info.error else "0")
            self._set_item(row, 7, info.error)

    def _set_item(self, row: int, col: int, text: str) -> None:
        item = QTableWidgetItem(text)
        if col in {2, 3, 4, 5, 6}:
            item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(row, col, item)

    def estimate(self) -> None:
        self.refresh_table()
        total_parts = sum(estimate_part_count(info, self.current_rule()) for info in self.infos if not info.error)
        self.log(f"预估完成：预计输出分卷总数 {total_parts}。注意：最终数量会以实际输出文件大小为准。")

    def save_config(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存配置", "mineru_pdf_rules.json", "JSON Files (*.json)")
        if not path:
            return
        rule = self.current_rule()
        save_config_to(rule, Path(path))
        save_last_config(rule)
        self.log(f"配置已保存：{path}")

    def load_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "加载配置", "", "JSON Files (*.json)")
        if not path:
            return
        try:
            rule = load_config_from(Path(path))
            self.apply_rule_to_ui(rule)
            save_last_config(rule)
            self.refresh_table()
            self.log(f"配置已加载：{path}")
        except Exception as exc:
            QMessageBox.warning(self, "加载失败", str(exc))

    def start_processing(self) -> None:
        if not self.infos:
            QMessageBox.information(self, "没有文件", "请先添加 PDF 文件。")
            return
        if not self.output_dir:
            QMessageBox.information(self, "没有输出目录", "请先选择输出目录。")
            return
        rule = self.current_rule()
        save_last_config(rule)
        self.refresh_table()
        self.progress.setValue(0)
        self.log("开始处理。")

        self.thread = QThread(self)
        self.worker = ProcessWorker(self.infos, self.output_dir, rule)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.log)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self.on_thread_finished)
        self.thread.start()
        self._update_buttons(processing=True)

    def stop_processing(self) -> None:
        if self.worker:
            self.worker.stop()
            self.log("已请求停止；当前文件处理完或到达安全停止点后会停止。")

    @Slot(int, int)
    def on_progress(self, done: int, total: int) -> None:
        if total <= 0:
            self.progress.setValue(0)
        else:
            self.progress.setValue(int(done * 100 / total))

    @Slot(dict)
    def on_finished(self, result: dict) -> None:
        self.last_result = result
        self.progress.setValue(100)
        self.log("处理完成。")
        summary = result.get("summary")
        if summary:
            self.log("\n" + str(summary))
        QMessageBox.information(self, "处理完成", "处理完成。已生成 manifest.json 和 summary.txt。")

    @Slot(str)
    def on_failed(self, error: str) -> None:
        self.log(f"处理失败：{error}")
        QMessageBox.warning(self, "处理失败", error)

    def on_thread_finished(self) -> None:
        self.worker = None
        self.thread = None
        self._update_buttons(processing=False)

    def open_output(self) -> None:
        target = self.output_dir
        if self.last_result:
            try:
                root = self.last_result["paths"]["root"]
                target = Path(root)
            except Exception:
                pass
        if target and target.exists():
            open_folder(target)
        else:
            QMessageBox.information(self, "无输出目录", "请先选择或生成输出目录。")

    def clear_list(self) -> None:
        if self.thread:
            QMessageBox.information(self, "正在处理", "处理过程中不能清空列表。")
            return
        self.infos.clear()
        self.refresh_table()
        self.log("列表已清空。")
        self._update_buttons()

    def _update_buttons(self, processing: bool = False) -> None:
        if processing:
            self.add_files_btn.setEnabled(False)
            self.add_folder_btn.setEnabled(False)
            self.output_btn.setEnabled(False)
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.estimate_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)
            return
        has_files = bool(self.infos)
        self.add_files_btn.setEnabled(True)
        self.add_folder_btn.setEnabled(True)
        self.output_btn.setEnabled(True)
        self.start_btn.setEnabled(has_files and self.output_dir is not None)
        self.stop_btn.setEnabled(False)
        self.estimate_btn.setEnabled(has_files)
        self.clear_btn.setEnabled(has_files)
        self.open_output_btn.setEnabled(self.output_dir is not None)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self.thread and self.thread.isRunning():
            reply = QMessageBox.question(self, "正在处理", "处理仍在运行。是否请求停止并退出？")
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            if self.worker:
                self.worker.stop()
            self.thread.quit()
            self.thread.wait(3000)
        try:
            save_last_config(self.current_rule())
        except Exception:
            pass
        event.accept()
