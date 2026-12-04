from pathlib import Path

from telegram_knowledge_base.domain.models import ChannelExport


def serialize_channel_export(export: ChannelExport) -> str:
    raise NotImplementedError


def write_channel_export(path: Path, export: ChannelExport) -> None:
    raise NotImplementedError
