"""Plain-text progress report for the terminal."""

from __future__ import annotations

from collections.abc import Sequence

from virtual_surgeon.domain.records import Measurement


def format_history(measurements: Sequence[Measurement]) -> str:
    if not measurements:
        return "No measurements yet. Run `python -m virtual_surgeon`, hold your arm, and press S to save."

    lines = [f"{'Date':<17} {'Angle':>7} {'Left to straight':>17} {'Change':>8}"]
    previous = None
    for m in measurements:
        change = "" if previous is None else f"{m.deficit_deg - previous.deficit_deg:+.1f}"
        lines.append(
            f"{m.measured_at:%Y-%m-%d %H:%M} {m.angle_deg:>6.1f}° {m.deficit_deg:>16.1f}° {change:>8}"
        )
        previous = m

    if len(measurements) > 1:
        gained = measurements[0].deficit_deg - measurements[-1].deficit_deg
        lines.append("")
        if gained > 0:
            lines.append(f"Since the first measurement: {gained:.1f}° better.")
        elif gained < 0:
            lines.append(f"Since the first measurement: {-gained:.1f}° worse.")
            lines.append("If your elbow is getting stiffer, mention it to your surgeon.")
        else:
            lines.append("Since the first measurement: no change.")
    lines.append("Camera readings are approximate (a few degrees); look at the trend, not single values.")
    return "\n".join(lines)
