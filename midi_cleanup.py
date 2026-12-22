"""Configurable, reversible MIDI cleanup and melodic path selection."""

from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from math import exp, isfinite
from typing import Callable

import pretty_midi


CLEANUP_DEFAULTS = {
    "enabled": True, "minimum_velocity": 0, "minimum_duration_ms": 0,
    "minimum_pitch": 0, "maximum_pitch": 127, "remove_duplicates": True,
    "correct_overlaps": True, "merge_gap_ms": 0, "merge_velocity_tolerance": 15,
    "merge_onset_threshold": .35, "merge_fragment_ms": 180,
    "suppress_harmonics": False, "harmonic_onset_ms": 35, "harmonic_overlap": .8,
    "harmonic_strength_ratio": .5, "correct_octave_errors": False,
    "octave_error_max_ms": 180, "max_polyphony": None, "extract_melody": True,
    "remove_pitch_bends": False, "quantize_strength": 0.0, "quantize_division": 4,
    "velocity_target": None, "phrase_gap_ms": 650,
    "melody_weights": {"detection": 1.0, "velocity": .6, "duration": .5,
                       "pitch_continuity": .35, "temporal_continuity": .18,
                       "octave_jump": .45, "harmonic": 1.2, "range": .35, "silence": .35},
}


def cleanup_options(*overrides: dict) -> dict:
    """Merge validated cleanup overrides, including individual melody weights."""
    result = deepcopy(CLEANUP_DEFAULTS)
    for values in overrides:
        if not isinstance(values, dict) or values.keys() - result.keys():
            raise ValueError(f"Invalid or unknown cleanup settings: {values}")
        for key, value in values.items():
            if key == "melody_weights":
                if not isinstance(value, dict) or value.keys() - result[key].keys():
                    raise ValueError("Invalid melody_weights.")
                result[key].update(value)
            else:
                result[key] = value
    for key, default in CLEANUP_DEFAULTS.items():
        value = result[key]
        if isinstance(default, bool):
            if type(value) is not bool:
                raise ValueError(f"{key} must be true or false.")
        elif key in {"max_polyphony", "velocity_target"}:
            if value is not None and (type(value) is not int or not 1 <= value <= 127):
                raise ValueError(f"{key} must be null or an integer from 1 to 127.")
        elif key == "melody_weights":
            if any(type(w) not in (int, float) or not isfinite(w) or w < 0 for w in value.values()):
                raise ValueError("Melody weights must be finite and nonnegative.")
        elif type(value) not in (int, float) or not isfinite(value) or value < 0:
            raise ValueError(f"{key} must be finite and nonnegative.")
    for key in ("minimum_velocity", "minimum_pitch", "maximum_pitch", "merge_velocity_tolerance"):
        if type(result[key]) is not int or result[key] > 127:
            raise ValueError(f"{key} must be an integer from 0 to 127.")
    for key in ("harmonic_overlap", "harmonic_strength_ratio", "merge_onset_threshold", "quantize_strength"):
        if result[key] > 1:
            raise ValueError(f"{key} must be in [0, 1].")
    if result["minimum_pitch"] > result["maximum_pitch"]:
        raise ValueError("minimum_pitch cannot exceed maximum_pitch.")
    if type(result["quantize_division"]) is not int or not 1 <= result["quantize_division"] <= 32:
        raise ValueError("quantize_division must be an integer from 1 to 32.")
    return result


def note_stats(midi: pretty_midi.PrettyMIDI) -> dict:
    notes = [note for instrument in midi.instruments for note in instrument.notes]
    durations = [float(1000 * (note.end - note.start)) for note in notes]
    active = maximum = 0
    for _, delta in sorted((time, delta) for note in notes for time, delta in ((note.start, 1), (note.end, -1))):
        active += delta
        maximum = max(maximum, active)
    return {"notes": len(notes), "pitch_range": [int(min(n.pitch for n in notes)), int(max(n.pitch for n in notes))] if notes else None,
            "max_polyphony": maximum, "average_velocity": round(float(sum(n.velocity for n in notes) / len(notes)), 3) if notes else None,
            "duration_ms": {"min": round(min(durations), 3), "mean": round(sum(durations) / len(durations), 3),
                            "max": round(max(durations), 3)} if durations else None}


@dataclass
class Evidence:
    strength: float
    onset: float | None = None


def velocity_evidence(note: pretty_midi.Note) -> Evidence:
    return Evidence(note.velocity / 127)


def harmonic_scores(notes: list, opts: dict, evidence: Callable, cancel=lambda: False) -> dict:
    """Require close onsets, substantial overlap, and weaker harmonic energy."""
    scores = {}
    recent = []
    for index, note in enumerate(sorted(notes, key=lambda n: (n.start, n.pitch))):
        if index % 100 == 0 and cancel():
            raise InterruptedError("MIDI cleanup cancelled")
        recent = [n for n in recent if note.start - n.start <= opts["harmonic_onset_ms"] / 1000]
        for other in recent:
            low, high = sorted((note, other), key=lambda n: n.pitch)
            if high.pitch - low.pitch not in (12, 19, 24, 28, 31, 34, 36):
                continue
            overlap = max(0, min(low.end, high.end) - max(low.start, high.start)) / (high.end - high.start)
            ratio = max(high.velocity / max(1, low.velocity), evidence(high).strength / max(.001, evidence(low).strength))
            if overlap >= opts["harmonic_overlap"] and ratio <= opts["harmonic_strength_ratio"]:
                scores[id(high)] = max(scores.get(id(high), 0), overlap * (1 - ratio))
        recent.append(note)
    return scores


def select_melody(notes: list, opts: dict, evidence: Callable = velocity_evidence, cancel=lambda: False) -> list:
    """Weighted interval path optimization with a free rest state between phrases."""
    weights = opts["melody_weights"]
    ordered = sorted(notes, key=lambda n: (n.end, n.start, n.pitch))
    ends = [n.end for n in ordered]
    harmonics = harmonic_scores(ordered, opts, evidence, cancel)
    scores, previous, prefix = [], [], []
    phrase_gap = opts["phrase_gap_ms"] / 1000
    for index, note in enumerate(ordered):
        if index % 100 == 0 and cancel():
            raise InterruptedError("Melody extraction cancelled")
        ev = evidence(note)
        outside = max(0, opts["minimum_pitch"] - note.pitch, note.pitch - opts["maximum_pitch"])
        reward = (weights["detection"] * ev.strength + weights["velocity"] * note.velocity / 127
                  + weights["duration"] * min(1, (note.end - note.start) / .5)
                  - weights["harmonic"] * harmonics.get(id(note), 0) - weights["range"] * outside / 12
                  - weights["silence"])
        # A phrase can start after silence, without a pitch-jump penalty from the previous phrase.
        eligible = bisect_right(ends, note.start + 1e-9, 0, index)
        boundary = bisect_right(ends, note.start - phrase_gap, 0, eligible)
        best, parent = 0.0, -1
        if boundary and scores[prefix[boundary - 1]] > best:
            parent = prefix[boundary - 1]
            best = scores[parent]
        for prior in range(boundary, eligible):
            old = ordered[prior]
            gap = max(0, note.start - old.end)
            jump = abs(note.pitch - old.pitch)
            transition = (weights["temporal_continuity"] * exp(-gap / .15)
                          - weights["pitch_continuity"] * min(jump, 24) / 12
                          - weights["octave_jump"] * (jump >= 12) * exp(-gap / .25))
            if scores[prior] + transition > best:
                best, parent = scores[prior] + transition, prior
        scores.append(best + reward)
        previous.append(parent)
        prefix.append(index if not prefix or scores[index] > scores[prefix[-1]] else prefix[-1])
    if not prefix or scores[prefix[-1]] <= 0:
        return []
    selected, index = [], prefix[-1]
    while index >= 0:
        selected.append(ordered[index])
        index = previous[index]
    return list(reversed(selected))


def melody_midi(midi: pretty_midi.PrettyMIDI, opts: dict, evidence: Callable = velocity_evidence, cancel=lambda: False) -> pretty_midi.PrettyMIDI:
    result = deepcopy(midi)
    notes = [n for instrument in result.instruments for n in instrument.notes]
    selected = {id(n) for n in select_melody(notes, opts, evidence, cancel)}
    for instrument in result.instruments:
        instrument.notes = [n for n in instrument.notes if id(n) in selected]
    return result


def clean_midi(midi: pretty_midi.PrettyMIDI, opts: dict, evidence: Callable = velocity_evidence,
               cancel=lambda: False) -> tuple[pretty_midi.PrettyMIDI, dict]:
    """Preserve metadata and timing, applying independent cleanup stages to a copy."""
    result = deepcopy(midi)
    counts = dict.fromkeys(("invalid", "velocity", "duration", "pitch_range", "duplicates", "overlaps", "overlap_notes_removed", "merged", "harmonics", "octaves", "polyphony", "pitch_bends", "quantized", "velocity_normalized"), 0)
    if not opts["enabled"]:
        return result, counts
    for instrument in result.instruments:
        if cancel():
            raise InterruptedError("MIDI cleanup cancelled")
        notes = instrument.notes
        for key, keep in (("invalid", lambda n: n.end > n.start),
                          ("velocity", lambda n: n.velocity >= opts["minimum_velocity"]),
                          ("pitch_range", lambda n: opts["minimum_pitch"] <= n.pitch <= opts["maximum_pitch"])):
            filtered = [n for n in notes if keep(n)]
            counts[key] += len(notes) - len(filtered)
            notes = filtered
        by_pitch = defaultdict(list)
        for index, note in enumerate(sorted(notes, key=lambda n: (n.start, -n.velocity, -n.end))):
            if index % 100 == 0 and cancel():
                raise InterruptedError("MIDI cleanup cancelled")
            group = by_pitch[note.pitch]
            if group:
                prior = group[-1]
                if opts["remove_duplicates"] and abs(prior.start - note.start) <= .005 and abs(prior.end - note.end) <= .005:
                    counts["duplicates"] += 1
                    continue
                if opts["correct_overlaps"] and prior.end > note.start:
                    counts["overlaps"] += 1
                    if prior.start == note.start:
                        counts["overlap_notes_removed"] += 1
                        continue
                    prior.end = note.start
                gap = note.start - prior.end
                shorter = min(prior.end - prior.start, note.end - note.start)
                longer = max(prior.end - prior.start, note.end - note.start)
                onset = evidence(note).onset
                fragment = shorter <= opts["merge_fragment_ms"] / 1000 and (onset is not None or shorter < longer * .5)
                if (opts["merge_gap_ms"] > 0 and 0 < gap <= opts["merge_gap_ms"] / 1000 and fragment
                        and abs(note.velocity - prior.velocity) <= opts["merge_velocity_tolerance"]
                        and (onset is None or onset < opts["merge_onset_threshold"])):
                    prior.end = max(prior.end, note.end)
                    counts["merged"] += 1
                    continue
            group.append(note)
        notes = sorted((n for group in by_pitch.values() for n in group), key=lambda n: (n.start, n.pitch))
        # Merge short fragments first so a valid sustained note can survive the duration filter.
        filtered = [n for n in notes if (n.end - n.start) * 1000 >= opts["minimum_duration_ms"] - 1e-6]
        counts["duration"] += len(notes) - len(filtered)
        notes = filtered
        if opts["suppress_harmonics"]:
            artifacts = harmonic_scores(notes, opts, evidence, cancel)
            counts["harmonics"] += len(artifacts)
            notes = [n for n in notes if id(n) not in artifacts]
        if opts["correct_octave_errors"]:
            for index, (left, note, right) in enumerate(zip(notes, notes[1:], notes[2:])):
                if index % 100 == 0 and cancel():
                    raise InterruptedError("MIDI cleanup cancelled")
                if left.end > note.start or note.end > right.start or abs(left.pitch - right.pitch) > 2:
                    continue
                target = round((left.pitch + right.pitch) / 2)
                if (abs(abs(note.pitch - target) - 12) <= 2 and (note.end - note.start) * 1000 <= opts["octave_error_max_ms"]
                        and max(note.start - left.end, right.start - note.end) * 1000 <= opts["phrase_gap_ms"]
                        and note.velocity < max(left.velocity, right.velocity)):
                    corrected = note.pitch + (12 if note.pitch < target else -12)
                    if (opts["minimum_pitch"] <= corrected <= opts["maximum_pitch"]
                            and not any(n is not note and n.pitch == corrected and n.start < note.end and n.end > note.start for n in notes)):
                        note.pitch = corrected
                        counts["octaves"] += 1
        instrument.notes = notes
        if opts["remove_pitch_bends"]:
            counts["pitch_bends"] += len(instrument.pitch_bends)
            instrument.pitch_bends = []
    limit = opts["max_polyphony"]
    if limit is not None:
        notes = sorted((n for instrument in result.instruments for n in instrument.notes), key=lambda n: (n.start, -n.velocity))
        if limit == 1 and opts["extract_melody"]:
            keep = {id(n) for n in select_melody(notes, opts, evidence, cancel)}
        else:
            active, keep = [], set()
            for index, note in enumerate(notes):
                if index % 100 == 0 and cancel():
                    raise InterruptedError("MIDI cleanup cancelled")
                active = [n for n in active if n.end > note.start]
                active.append(note)
                keep.add(id(note))
                if len(active) > limit:
                    weakest = min(active, key=lambda n: (evidence(n).strength + n.velocity / 127, n.end - n.start))
                    active.remove(weakest)
                    keep.remove(id(weakest))
        counts["polyphony"] = len(notes) - len(keep)
        for instrument in result.instruments:
            instrument.notes = [n for n in instrument.notes if id(n) in keep]
    notes = [n for instrument in result.instruments for n in instrument.notes]
    if opts["quantize_strength"]:
        step = result.resolution / opts["quantize_division"]
        for note in notes:
            tick = result.time_to_tick(note.start)
            target = result.tick_to_time(int(round(round(tick / step) * step)))
            shift = (target - note.start) * opts["quantize_strength"]
            if shift:
                note.start += shift
                note.end += shift
                counts["quantized"] += 1
    if opts["velocity_target"] is not None and notes:
        scale = opts["velocity_target"] / (sum(n.velocity for n in notes) / len(notes))
        for note in notes:
            velocity = max(1, min(127, round(note.velocity * scale)))
            counts["velocity_normalized"] += velocity != note.velocity
            note.velocity = velocity
    return result, counts
