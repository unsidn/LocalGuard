"""Windows notifications, serialized background scans and per-user instance activation."""
import ctypes
from ctypes.wintypes import MSG
import hashlib
import os
import time
import tempfile
from PySide6.QtCore import QLockFile

from PySide6.QtCore import (QObject, QRunnable, QThreadPool, QTimer, Signal, Slot,
                            QAbstractNativeEventFilter, Qt)
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def instance_server(app, name=None):
    identity = os.path.normcase(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")))
    name = name or "LocalGuard-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    server = QLocalServer(app)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    # Windows permits more than one server on a named pipe.
    server.lock = QLockFile(os.path.join(tempfile.gettempdir(), name+".lock"))
    server.lock.setStaleLockTime(0)
    if server.lock.tryLock(0):
        if server.listen(name):
            return server
        server.lock.unlock()
        raise OSError(server.errorString())
    client = QLocalSocket()
    for _ in range(25):
        client.connectToServer(name)
        if client.waitForConnected(100):
            client.disconnectFromServer()
            break
        client.abort()
        time.sleep(.04)
    else:
        raise OSError("无法连接到已运行的 LocalGuard，请检查进程或临时目录权限。")
    return None


def handle_activation(server, panel):
    def activate():
        while server.hasPendingConnections():
            client = server.nextPendingConnection()
            client.close()
            client.deleteLater()
            panel.open_window()
    server.newConnection.connect(activate)
    activate()


class NativeEvents(QAbstractNativeEventFilter):
    def __init__(self, notify):
        super().__init__()
        self.notify = notify

    def nativeEventFilter(self, kind, message):
        if bytes(kind) == b"windows_generic_MSG":
            msg = MSG.from_address(int(message))
            # WM_DEVICECHANGE, WM_DISPLAYCHANGE, WM_POWERBROADCAST
            if msg.message in (0x219, 0x7E, 0x218):
                self.notify()
        return False, 0


def collect(readers):
    pending, failed = {}, []
    for label, reader in readers:
        try:
            pending[label] = reader()
        except Exception as exc:
            # Never interpret an unavailable device source as an unplug.
            failed.append(label)
            import logging
            logging.getLogger(__name__).debug("Scan failed: %s: %s", label, exc)
    return pending, failed


class Work(QRunnable):
    def __init__(self, readers, result):
        super().__init__()
        self.readers, self.result = readers, result

    def run(self):
        self.result.emit(*collect(self.readers))


class Scanner(QObject):
    result = Signal(object, object)

    def __init__(self, app, readers, deliver):
        super().__init__(app)
        self.readers, self.deliver = readers, deliver
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.busy = self.again = self.stopped = False
        self.result.connect(self.finish, Qt.QueuedConnection)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.request)
        self.events = NativeEvents(self.notify)
        app.installNativeEventFilter(self.events)
        app.aboutToQuit.connect(self.stop)

    def notify(self):
        if not self.stopped and not self.delay.isActive():
            self.delay.start(100)

    def request(self):
        if self.stopped:
            return
        if self.busy:
            self.again = True
            return
        self.busy = True
        self.pool.start(Work(self.readers, self.result))

    @Slot(object, object)
    def finish(self, pending, failed):
        self.busy = False
        if self.stopped:
            return
        self.deliver(pending, failed)
        if self.again:
            self.again = False
            self.request()

    def stop(self):
        self.stopped = True
        self.delay.stop()
        self.parent().removeNativeEventFilter(self.events)
        self.pool.waitForDone()
