"""Formatting utilities (Indian Rupee numbering and display helpers)."""

from __future__ import annotations

import math


def format_inr(amount: float | int | None, decimals: int = 0) -> str:
    """Format a numeric amount using Indian Rupee digit grouping (e.g. ₹56,84,841)."""
    if amount is None:
        return "₹0" if decimals == 0 else f"₹0.{'0' * decimals}"
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return "₹0" if decimals == 0 else f"₹0.{'0' * decimals}"
    if math.isnan(value) or math.isinf(value):
        return "₹0" if decimals == 0 else f"₹0.{'0' * decimals}"

    sign = "-" if value < 0 else ""
    abs_val = abs(value)
    formatted = f"{abs_val:.{decimals}f}"
    if "." in formatted:
        int_part, dec_part = formatted.split(".", 1)
        dec_suffix = f".{dec_part}"
    else:
        int_part = formatted
        dec_suffix = ""

    if len(int_part) <= 3:
        grouped = int_part
    else:
        last_three = int_part[-3:]
        rest = int_part[:-3]
        pairs = []
        while len(rest) > 2:
            pairs.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            pairs.append(rest)
        grouped = ",".join(reversed(pairs)) + "," + last_three

    return f"{sign}₹{grouped}{dec_suffix}"
