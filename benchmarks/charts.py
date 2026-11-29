"""Dependency-free SVG charts for the benchmark reports (they render on GitHub and in MkDocs)."""

from html import escape

PALETTE = ("#2563eb", "#16a34a", "#d97706", "#dc2626", "#7c3aed")


def _nice_max(value: float) -> float:
    if value <= 0:
        return 1.0
    magnitude = 10 ** (len(str(int(value))) - 1) if value >= 1 else 0.1
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * magnitude:
            return step * magnitude
    return 10 * magnitude


def bar_chart(
    title: str,
    categories: list[str],
    series: dict[str, list[float]],
    unit: str,
    width: int = 640,
    height: int = 320,
) -> str:
    """Grouped bars: one group per category, one bar per series."""
    left, right, top, bottom = 64, 16, 44, 56
    plot_w, plot_h = width - left - right, height - top - bottom
    peak = _nice_max(max((v for values in series.values() for v in values), default=1.0))
    group_w = plot_w / max(len(categories), 1)
    bar_w = min(48.0, group_w * 0.8 / max(len(series), 1))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{escape(title)}" font-family="system-ui, sans-serif" font-size="12">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="{width / 2}" y="24" text-anchor="middle" font-size="14" font-weight="600">{escape(title)}</text>',
    ]
    for tick in range(5):
        value = peak * tick / 4
        y = top + plot_h - plot_h * tick / 4
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#e5e7eb"/>'
        )
        label = f"{value:g}"
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" fill="#475569">{label}</text>'
        )
    parts.append(
        f'<text x="14" y="{top + plot_h / 2}" transform="rotate(-90 14 {top + plot_h / 2})" text-anchor="middle" '
        f'fill="#475569">{escape(unit)}</text>'
    )
    for index, category in enumerate(categories):
        group_x = left + group_w * index + group_w / 2
        for position, values in enumerate(series.values()):
            value = values[index]
            bar_h = plot_h * value / peak
            x = group_x - bar_w * len(series) / 2 + bar_w * position
            y = top + plot_h - bar_h
            color = PALETTE[position % len(PALETTE)]
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w - 2:.1f}" height="{bar_h:.1f}" fill="{color}"/>'
            )
            parts.append(
                f'<text x="{x + (bar_w - 2) / 2:.1f}" y="{y - 4:.1f}" text-anchor="middle" fill="#0f172a" '
                f'font-size="10">{value:g}</text>'
            )
        parts.append(
            f'<text x="{group_x:.1f}" y="{top + plot_h + 18}" text-anchor="middle" fill="#0f172a">{escape(category)}</text>'
        )
    legend_x = left
    for position, name in enumerate(series):
        color = PALETTE[position % len(PALETTE)]
        parts.append(
            f'<rect x="{legend_x}" y="{height - 22}" width="12" height="12" fill="{color}"/>'
        )
        parts.append(
            f'<text x="{legend_x + 18}" y="{height - 12}" fill="#0f172a">{escape(name)}</text>'
        )
        legend_x += 28 + 7 * len(name)
    parts.append("</svg>")
    return "\n".join(parts)
