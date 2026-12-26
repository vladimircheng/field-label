"""Serial, coalescing writer. UI and worker never share mutable geometry."""

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtSignal

from .export import export_scene


class Write(QRunnable):
    def __init__(self, queue, idx, data, force):
        super().__init__()
        self.queue = queue
        self.args = (queue.cat, idx, data, force)

    def run(self):
        try:
            export_scene(*self.args)
        except Exception as e:
            self.queue.done.emit(self.args[1], str(e))
        else:
            self.queue.done.emit(self.args[1], "")


class Writer(QObject):
    done = pyqtSignal(int, str)
    state = pyqtSignal()

    def __init__(self, cat, parent):
        super().__init__(parent)
        self.cat = cat
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.pending = {}
        self.active = None
        self.errors = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next)
        self.done.connect(self.finish)

    @property
    def busy(self):
        return self.active is not None or bool(self.pending)

    def add(self, idx, data, force=False):
        self.errors.pop(idx, None)
        force = force or (idx in self.pending and self.pending[idx][1])
        self.pending[idx] = (data, force)
        self.state.emit()
        if self.active is None:
            self.timer.start(0 if force else 400)

    def next(self):
        if self.active is not None or not self.pending:
            return
        self.timer.stop()
        self.active = next(iter(self.pending))
        self.pool.start(Write(self, self.active, *self.pending.pop(self.active)))
        self.state.emit()

    def finish(self, idx, error):
        if error and idx not in self.pending:
            self.errors[idx] = error
        self.active = None
        self.next()
        self.state.emit()
