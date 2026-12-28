"""Минималистичные иконки для кнопок решений по письмам."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def action_icon(kind: str, color: str = "#ffffff", size: int = 32) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.6, size / 16))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    drawers = {
        "personal": _draw_person,
        "receipt": _draw_receipt,
        "spam": _draw_spam,
        "trash": _draw_trash,
        "skip": _draw_keep,
    }
    drawers.get(kind, _draw_keep)(painter, size)
    painter.end()
    return QIcon(pixmap)


def _draw_person(painter: QPainter, size: int) -> None:
    painter.drawEllipse(QRectF(size * 0.34, size * 0.16, size * 0.32, size * 0.32))
    path = QPainterPath()
    path.moveTo(size * 0.22, size * 0.82)
    path.quadTo(size * 0.50, size * 0.50, size * 0.78, size * 0.82)
    painter.drawPath(path)


def _draw_receipt(painter: QPainter, size: int) -> None:
    path = QPainterPath()
    path.moveTo(size * 0.28, size * 0.16)
    path.lineTo(size * 0.72, size * 0.16)
    path.lineTo(size * 0.72, size * 0.78)
    path.lineTo(size * 0.62, size * 0.70)
    path.lineTo(size * 0.52, size * 0.78)
    path.lineTo(size * 0.42, size * 0.70)
    path.lineTo(size * 0.28, size * 0.78)
    path.closeSubpath()
    painter.drawPath(path)
    painter.drawLine(QPointF(size * 0.38, size * 0.34), QPointF(size * 0.62, size * 0.34))
    painter.drawLine(QPointF(size * 0.38, size * 0.48), QPointF(size * 0.62, size * 0.48))
    painter.drawLine(QPointF(size * 0.38, size * 0.60), QPointF(size * 0.54, size * 0.60))


def _draw_spam(painter: QPainter, size: int) -> None:
    painter.drawEllipse(QRectF(size * 0.18, size * 0.18, size * 0.64, size * 0.64))
    painter.drawLine(QPointF(size * 0.32, size * 0.32), QPointF(size * 0.68, size * 0.68))


def _draw_trash(painter: QPainter, size: int) -> None:
    painter.drawLine(QPointF(size * 0.30, size * 0.30), QPointF(size * 0.70, size * 0.30))
    painter.drawLine(QPointF(size * 0.42, size * 0.22), QPointF(size * 0.58, size * 0.22))
    painter.drawRoundedRect(QRectF(size * 0.32, size * 0.30, size * 0.36, size * 0.50), 2, 2)
    painter.drawLine(QPointF(size * 0.42, size * 0.40), QPointF(size * 0.42, size * 0.70))
    painter.drawLine(QPointF(size * 0.50, size * 0.40), QPointF(size * 0.50, size * 0.70))
    painter.drawLine(QPointF(size * 0.58, size * 0.40), QPointF(size * 0.58, size * 0.70))


def _draw_keep(painter: QPainter, size: int) -> None:
    painter.drawRoundedRect(QRectF(size * 0.22, size * 0.28, size * 0.56, size * 0.46), 3, 3)
    path = QPainterPath()
    path.moveTo(size * 0.22, size * 0.34)
    path.lineTo(size * 0.50, size * 0.54)
    path.lineTo(size * 0.78, size * 0.34)
    painter.drawPath(path)
