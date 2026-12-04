"""单实例：QLocalServer / QLocalSocket 命名管道 `Letu3-SingleInstance`。"""

from __future__ import annotations

import json

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app import logging_setup

log = logging_setup.get_logger("shell.single_instance")


class SingleInstance(QObject):
    """第一个实例 listen，后续实例把 argv 发过去后退出。"""

    messageReceived = Signal(list)  # list[str]

    def __init__(self, key: str = "Letu3-SingleInstance", parent=None) -> None:
        super().__init__(parent)
        self._key = key
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_new_connection)
        self._probe: QLocalSocket | None = None
        self._buffers: dict[QLocalSocket, bytes] = {}

    # ------------------------------------------------------------------ api
    def try_lock(self) -> bool:
        """返回 True 表示本进程是首实例（P2-23）。

        先 listen 再按需探测：无条件 removeServer 会删掉刚被别的实例创建的
        管道，造成「两个实例都以为自己是首实例」的竞态。
        """
        if self._server.listen(self._key):
            return True
        if self._server.serverError() == QLocalServer.SocketError.AddressInUseError:
            # 仅 AddressInUse 才可能是已有实例，这时才确认能否连上
            probe = QLocalSocket()
            probe.connectToServer(self._key)
            if probe.waitForConnected(300):
                self._probe = probe
                log.info("second instance detected, will forward argv")
                return False
            # 连不上监听端：上次进程遗留的陈旧管道，清理后只重试一次
            if QLocalServer.removeServer(self._key) and self._server.listen(self._key):
                return True
        log.warning(
            "listen failed: %s (error=%s), running without single-instance",
            self._server.errorString(), self._server.serverError(),
        )
        return True  # 兜底：宁可多开也不要起不来

    def send_to_primary(self, open_paths: list[str]) -> bool:
        """第二实例调用：把命令行参数转发给首实例。"""
        socket = self._probe
        if socket is None:
            return False
        payload = json.dumps({"argv": list(open_paths)}, ensure_ascii=False).encode("utf-8")
        written = socket.write(payload)
        if written != len(payload):
            log.warning(
                "forwarded payload partially written: %d/%d bytes", written, len(payload)
            )
            return False
        socket.flush()
        if not socket.waitForBytesWritten(500):
            log.warning("forwarded payload not written: %s", socket.errorString())
            return False
        socket.disconnectFromServer()
        return True

    # -------------------------------------------------------------- internal
    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            self._buffers[socket] = b""
            socket.readyRead.connect(lambda s=socket: self._on_ready_read(s))
            socket.disconnected.connect(lambda s=socket: self._on_disconnected(s))

    def _on_ready_read(self, socket: QLocalSocket) -> None:
        buffer = self._buffers.get(socket, b"") + bytes(socket.readAll())
        self._buffers[socket] = buffer
        if not buffer:
            return
        try:
            data = json.loads(buffer.decode("utf-8"))
        except ValueError:
            return
        self._buffers[socket] = b""
        argv = data.get("argv") if isinstance(data, dict) else None
        if isinstance(argv, list):
            paths = [str(item) for item in argv if isinstance(item, str) and item]
            log.info("received from second instance: %s", paths)
            self.messageReceived.emit(paths)

    def _on_disconnected(self, socket: QLocalSocket) -> None:
        self._buffers.pop(socket, None)
        socket.deleteLater()
