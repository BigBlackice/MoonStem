"""General MIDI program mapping and independent-channel Type 1 serialization."""

from io import BytesIO
from pathlib import Path
import logging

import mido
import pretty_midi

LOG = logging.getLogger("moonstem")
MELODIC_CHANNELS = tuple(channel for channel in range(16) if channel != 9)


class ChannelExhaustionError(ValueError):
    """The arrangement cannot fit on a single General MIDI port."""


def apply_mapping(midi: pretty_midi.PrettyMIDI, mapping: dict | None) -> None:
    """Map a processed MIDI object without changing its note or timing data."""
    if mapping is not None:
        for instrument in midi.instruments:
            instrument.program = mapping["program"]
            instrument.is_drum = mapping["is_drum"]


def allocate_channels(midi: pretty_midi.PrettyMIDI) -> list[int]:
    melodic = sum(not instrument.is_drum for instrument in midi.instruments)
    if melodic > len(MELODIC_CHANNELS):
        raise ChannelExhaustionError(
            f"{melodic} melodic tracks exceed the 15 independent GM channels. "
            "Use individual MIDI files or reduce the number of melodic tracks (including multiple pitch bends)."
        )
    drum_programs = {instrument.program for instrument in midi.instruments if instrument.is_drum}
    if len(drum_programs) > 1:
        raise ChannelExhaustionError("Multiple drum kits cannot share GM percussion channel 10. Use the same drum program or individual MIDI files.")
    melodic_channels = iter(MELODIC_CHANNELS)
    return [9 if instrument.is_drum else next(melodic_channels) for instrument in midi.instruments]


def write_channel_midi(midi: pretty_midi.PrettyMIDI, path: Path) -> None:
    """Reuse Pretty MIDI's timing serialization and explicitly allocate each track's channel."""
    channels = allocate_channels(midi)
    if channels.count(9) > 1:
        LOG.warning("Multiple percussion tracks share GM channel 10; overlapping identical drum notes can interact.")
    # Pretty MIDI indexes channels by track number, including drums. Reassign channels
    # after serialization to prevent wraparound or collisions without touching event timing.
    with BytesIO() as buffer:
        midi.write(buffer)
        buffer.seek(0)
        output = mido.MidiFile(file=buffer, charset=getattr(midi, "_charset", "latin1"))
        if len(output.tracks) != len(channels) + 1:
            raise RuntimeError("Unexpected MIDI track count during channel assignment.")
        output.type = 1
        for track, channel in zip(output.tracks[1:], channels):
            for message in track:
                if hasattr(message, "channel"):
                    message.channel = channel
        output.save(str(path))
