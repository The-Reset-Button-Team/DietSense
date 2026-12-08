"""
DietSense — Unified Meal Plan Export Service

Provides a single canonical data normalizer and three consistent exporters:
1. PDF Export (ReportLab, multi-page, Unicode/INR support, repeating table headers, page numbers)
2. Markdown Export (GitHub/Notion-ready Markdown with tables and lists)
3. WhatsApp / Plain-Text Export (clean plain text, no Markdown syntax, INR-safe)
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# ─── Slot Ordering & Labels ──────────────────────────────────────────────────

SLOT_ORDER = {
    "early_morning": 1,
    "early morning": 1,
    "breakfast": 2,
    "morning_snack": 3,
    "morning snack": 3,
    "mid_morning": 3,
    "mid morning": 3,
    "lunch": 4,
    "evening_snack": 5,
    "evening snack": 5,
    "snack": 5,
    "snacks": 5,
    "pre-workout": 6,
    "post-workout": 7,
    "dinner": 8,
}

CANONICAL_SLOT_LABELS = {
    "early_morning": "Early Morning",
    "early morning": "Early Morning",
    "breakfast": "Breakfast",
    "morning_snack": "Morning Snack",
    "morning snack": "Morning Snack",
    "mid_morning": "Morning Snack",
    "mid morning": "Morning Snack",
    "lunch": "Lunch",
    "evening_snack": "Evening Snack",
    "evening snack": "Evening Snack",
    "snack": "Evening Snack",
    "snacks": "Snacks",
    "dinner": "Dinner",
}


def _clean_text(value: Any) -> str:
    """Safely converts a value to a stripped string, returning '' for None/null."""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in ("none", "null", "undefined", "nan"):
        return ""
    return text


def _safe_float(value: Any) -> Optional[float]:
    """Converts numeric values to float, returning None if missing or invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        if num != num:  # NaN check
            return None
        return num
    except (TypeError, ValueError):
        return None


def _format_num(value: Optional[float], decimals: int = 0) -> str:
    if value is None:
        return "—"
    if decimals == 0 or abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.{decimals}f}"


def _format_currency(amount: Optional[float], currency_symbol: str = "₹") -> str:
    if amount is None:
        return "—"
    if abs(amount - round(amount)) < 0.01:
        return f"{currency_symbol}{int(round(amount))}"
    return f"{currency_symbol}{amount:.2f}"


def _canonical_slot_key(raw_slot: str) -> str:
    key = raw_slot.strip().lower().replace("-", "_").replace(" ", "_")
    return key or "meal"


def _canonical_slot_label(raw_slot: str) -> str:
    cleaned = _clean_text(raw_slot)
    if not cleaned:
        return "Meal"
    lowered = cleaned.lower().replace("_", " ").strip()
    if lowered in CANONICAL_SLOT_LABELS:
        return CANONICAL_SLOT_LABELS[lowered]
    key = _canonical_slot_key(cleaned)
    if key in CANONICAL_SLOT_LABELS:
        return CANONICAL_SLOT_LABELS[key]
    return cleaned.replace("_", " ").title()


def _normalize_ingredients(raw_ingredients: Any) -> List[Dict[str, str]]:
    """Normalizes ingredient lists from strings or dicts into {name, quantity, note}."""
    if not raw_ingredients or not isinstance(raw_ingredients, list):
        return []
    result: List[Dict[str, str]] = []
    for ing in raw_ingredients:
        if isinstance(ing, str):
            name = _clean_text(ing)
            if name:
                result.append({"name": name, "quantity": "", "note": ""})
        elif isinstance(ing, dict):
            name = _clean_text(ing.get("name") or ing.get("food_name") or ing.get("ingredient"))
            if not name:
                continue
            qty = _clean_text(ing.get("quantity") or ing.get("qty") or ing.get("amount"))
            if not qty and ing.get("grams") is not None:
                grams = _safe_float(ing.get("grams"))
                if grams is not None and grams > 0:
                    qty = f"{_format_num(grams)}g"
            elif qty and ing.get("unit"):
                unit = _clean_text(ing.get("unit"))
                if unit and unit.lower() not in qty.lower():
                    qty = f"{qty} {unit}"
            note = _clean_text(ing.get("note") or ing.get("notes"))
            result.append({"name": name, "quantity": qty, "note": note})
    return result


def _normalize_instructions(raw_steps: Any) -> List[str]:
    if not raw_steps:
        return []
    if isinstance(raw_steps, str):
        parts = [s.strip() for s in re.split(r"\n+", raw_steps) if s.strip()]
        return parts
    if isinstance(raw_steps, list):
        out: List[str] = []
        for s in raw_steps:
            if isinstance(s, str) and _clean_text(s):
                out.append(_clean_text(s))
            elif isinstance(s, dict):
                inst = _clean_text(s.get("instruction") or s.get("step") or s.get("text"))
                if inst:
                    out.append(inst)
        return out
    return []


def _normalize_meal_item(item: Dict[str, Any]) -> Dict[str, Any]:
    raw_slot = _clean_text(
        item.get("slot")
        or item.get("slotName")
        or item.get("slot_name")
        or item.get("slotId")
        or item.get("key")
        or "Meal"
    )
    slot_key = _canonical_slot_key(raw_slot)
    slot_label = _canonical_slot_label(raw_slot)
    time_slot = _clean_text(item.get("time_slot") or item.get("timeSlot"))

    name = _clean_text(item.get("name") or item.get("backendName")) or "Unnamed Meal"
    description = _clean_text(item.get("description") or item.get("tagline") or item.get("reason"))
    ingredients = _normalize_ingredients(item.get("ingredients"))

    prep_mins = _safe_float(item.get("prep_time_mins") if item.get("prep_time_mins") is not None else item.get("prepTimeMins"))
    cook_mins = _safe_float(item.get("cook_time_mins") if item.get("cook_time_mins") is not None else item.get("cookTimeMins"))
    total_prep_mins: Optional[float] = None
    if prep_mins is not None and cook_mins is not None:
        total_prep_mins = prep_mins + cook_mins
    elif prep_mins is not None:
        total_prep_mins = prep_mins
    elif cook_mins is not None:
        total_prep_mins = cook_mins

    calories = _safe_float(item.get("calories"))
    protein_g = _safe_float(item.get("protein_g") if item.get("protein_g") is not None else item.get("protein"))
    carbs_g = _safe_float(item.get("carbs_g") if item.get("carbs_g") is not None else item.get("carbs"))
    fat_g = _safe_float(item.get("fat_g") if item.get("fat_g") is not None else item.get("fat"))
    fiber_g = _safe_float(
        item.get("fiber_g")
        if item.get("fiber_g") is not None
        else (item.get("fibre") if item.get("fibre") is not None else item.get("fiber"))
    )

    estimated_cost = _safe_float(
        item.get("estimated_cost")
        if item.get("estimated_cost") is not None
        else item.get("estimatedCost")
    )
    cost_formatted = _clean_text(item.get("cost_formatted") or item.get("costFormatted"))
    if not cost_formatted and estimated_cost is not None:
        cost_formatted = _format_currency(estimated_cost)

    cost_breakdown = item.get("cost_breakdown") or item.get("costBreakdown")
    is_cost_complete = True
    if isinstance(cost_breakdown, dict) and cost_breakdown.get("is_complete") is False:
        is_cost_complete = False
    elif _clean_text(item.get("budget_status") or item.get("budgetStatus")) == "incomplete_cost":
        is_cost_complete = False

    price_type = _clean_text(item.get("price_type") or item.get("priceType"))
    instructions = _normalize_instructions(item.get("instructions") or item.get("steps"))
    notes = _normalize_instructions(item.get("notes") or item.get("solo_hacks") or item.get("soloHacks"))

    return {
        "slot_key": slot_key,
        "slot_label": slot_label,
        "slot_order": SLOT_ORDER.get(slot_key, SLOT_ORDER.get(slot_label.lower(), 50)),
        "time_slot": time_slot,
        "name": name,
        "description": description,
        "ingredients": ingredients,
        "prep_time_mins": prep_mins,
        "cook_time_mins": cook_mins,
        "total_prep_mins": total_prep_mins,
        "calories": calories,
        "protein_g": protein_g,
        "carbs_g": carbs_g,
        "fat_g": fat_g,
        "fiber_g": fiber_g,
        "estimated_cost": estimated_cost,
        "cost_formatted": cost_formatted,
        "is_cost_complete": is_cost_complete,
        "price_type": price_type,
        "instructions": instructions,
        "notes": notes,
    }


def _compute_day_summary(meals: List[Dict[str, Any]], raw_budget_summary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cal_vals = [m["calories"] for m in meals if m["calories"] is not None]
    prot_vals = [m["protein_g"] for m in meals if m["protein_g"] is not None]
    carb_vals = [m["carbs_g"] for m in meals if m["carbs_g"] is not None]
    fat_vals = [m["fat_g"] for m in meals if m["fat_g"] is not None]
    fiber_vals = [m["fiber_g"] for m in meals if m["fiber_g"] is not None]

    nutrition = {
        "total_calories": sum(cal_vals) if cal_vals else None,
        "total_protein_g": sum(prot_vals) if prot_vals else None,
        "total_carbs_g": sum(carb_vals) if carb_vals else None,
        "total_fat_g": sum(fat_vals) if fat_vals else None,
        "total_fiber_g": sum(fiber_vals) if fiber_vals else None,
        "has_missing_nutrition": any(
            m["calories"] is None or m["protein_g"] is None or m["carbs_g"] is None or m["fat_g"] is None
            for m in meals
        ) if meals else False,
    }

    # Budget aggregation
    meal_costs: List[Dict[str, Any]] = []
    known_cost_sum = 0.0
    has_any_cost = False
    incomplete_slots: List[str] = []

    for m in meals:
        cost = m["estimated_cost"]
        if cost is not None:
            has_any_cost = True
            known_cost_sum += cost
            if not m["is_cost_complete"]:
                incomplete_slots.append(m["slot_label"])
            meal_costs.append({
                "slot_label": m["slot_label"],
                "slot_key": m["slot_key"],
                "cost": cost,
                "cost_formatted": m["cost_formatted"] or _format_currency(cost),
                "is_complete": m["is_cost_complete"],
            })
        else:
            incomplete_slots.append(m["slot_label"])

    selected_budget_amount: Optional[float] = None
    selected_budget_type: str = ""
    if isinstance(raw_budget_summary, dict):
        selected_budget_amount = _safe_float(raw_budget_summary.get("budget_amount"))
        selected_budget_type = _clean_text(raw_budget_summary.get("budget_type"))
        if raw_budget_summary.get("daily_total_cost") is not None:
            has_any_cost = True
        if raw_budget_summary.get("is_complete") is False:
            for s in raw_budget_summary.get("incomplete_slots") or []:
                lbl = _canonical_slot_label(str(s))
                if lbl not in incomplete_slots:
                    incomplete_slots.append(lbl)

    daily_total_cost: Optional[float] = None
    if isinstance(raw_budget_summary, dict) and _safe_float(raw_budget_summary.get("daily_total_cost")) is not None:
        daily_total_cost = _safe_float(raw_budget_summary.get("daily_total_cost"))
    elif has_any_cost:
        daily_total_cost = known_cost_sum

    is_cost_complete = has_any_cost and len(incomplete_slots) == 0
    if isinstance(raw_budget_summary, dict) and raw_budget_summary.get("is_complete") is False:
        is_cost_complete = False

    selected_budget_label = ""
    if selected_budget_amount is not None:
        unit_label = "per day" if selected_budget_type == "per_day" else "per meal"
        selected_budget_label = f"{_format_currency(selected_budget_amount)} {unit_label}"

    budget = {
        "has_pricing": has_any_cost,
        "meal_costs": meal_costs,
        "daily_total_cost": daily_total_cost,
        "daily_total_formatted": _format_currency(daily_total_cost) if daily_total_cost is not None else "—",
        "is_complete": is_cost_complete,
        "incomplete_slots": incomplete_slots,
        "selected_budget_amount": selected_budget_amount,
        "selected_budget_label": selected_budget_label,
    }

    return {"nutrition": nutrition, "budget": budget}


def normalize_meal_plan_for_export(plan_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalizes any DietSense meal plan dictionary (saved DB plan, live frontend plan,
    or 7-day weekly plan) into a single canonical structure used by all exporters.
    """
    generated_date = (
        _clean_text(plan_data.get("date"))
        or _clean_text(plan_data.get("generated_date"))
        or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )
    target_calories = _safe_float(plan_data.get("target_calories") or plan_data.get("targetCalories"))
    plan_status = _clean_text(plan_data.get("status"))

    # Dietary preferences & goal
    prefs: List[str] = []
    dietary_pref = _clean_text(
        plan_data.get("dietary_preference")
        or plan_data.get("dietary_pref")
        or (plan_data.get("preferences") or {}).get("dietary_preference") if isinstance(plan_data.get("preferences"), dict) else ""
    )
    if dietary_pref:
        prefs.append(dietary_pref.replace("_", " ").title())
    goal = _clean_text(
        plan_data.get("goal")
        or ((plan_data.get("preferences") or {}).get("goal") if isinstance(plan_data.get("preferences"), dict) else "")
    )
    if goal:
        prefs.append(f"Goal: {goal.replace('_', ' ').title()}")
    allergies = plan_data.get("allergies") or (
        plan_data.get("preferences", {}).get("allergies") if isinstance(plan_data.get("preferences"), dict) else None
    )
    if isinstance(allergies, list) and allergies:
        clean_allergies = [_clean_text(a) for a in allergies if _clean_text(a)]
        if clean_allergies:
            prefs.append(f"Avoid: {', '.join(clean_allergies)}")

    raw_budget_summary = plan_data.get("budget_summary") or plan_data.get("budgetSummary")
    if not raw_budget_summary and plan_data.get("budget_amount") is not None:
        raw_budget_summary = {
            "budget_amount": plan_data.get("budget_amount"),
            "budget_type": plan_data.get("budget_type") or "per_meal",
        }

    # Support multi-day (`days`) or single-day (`items`)
    raw_days = plan_data.get("days")
    days: List[Dict[str, Any]] = []

    if isinstance(raw_days, list) and len(raw_days) > 0:
        for idx, d in enumerate(raw_days, start=1):
            if not isinstance(d, dict):
                continue
            day_items = d.get("items") or []
            meals = sorted([_normalize_meal_item(it) for it in day_items if isinstance(it, dict)], key=lambda m: m["slot_order"])
            day_date = _clean_text(d.get("date")) or f"Day {idx}"
            day_label = _clean_text(d.get("label")) or (f"Day {idx} ({day_date})" if day_date != f"Day {idx}" else f"Day {idx}")
            summary = _compute_day_summary(meals, d.get("budget_summary") or raw_budget_summary)
            days.append({
                "day_index": idx,
                "date": day_date,
                "label": day_label,
                "meals": meals,
                "nutrition": summary["nutrition"],
                "budget": summary["budget"],
            })
    else:
        raw_items = plan_data.get("items") or []
        meals = sorted([_normalize_meal_item(it) for it in raw_items if isinstance(it, dict)], key=lambda m: m["slot_order"])
        summary = _compute_day_summary(meals, raw_budget_summary)
        days.append({
            "day_index": 1,
            "date": generated_date,
            "label": f"Daily Meal Plan ({generated_date})",
            "meals": meals,
            "nutrition": summary["nutrition"],
            "budget": summary["budget"],
        })

    duration_label = _clean_text(plan_data.get("duration"))
    if not duration_label:
        duration_label = f"{len(days)} Days" if len(days) > 1 else "1 Day"

    # Collect additional notes / instructions across all meals or top-level
    additional_notes: List[str] = []
    top_notes = _normalize_instructions(plan_data.get("notes") or plan_data.get("additional_info"))
    additional_notes.extend(top_notes)

    return {
        "brand": "DietSense",
        "title": "Meal Plan",
        "generated_date": generated_date,
        "duration_label": duration_label,
        "is_multi_day": len(days) > 1,
        "target_calories": target_calories,
        "status": plan_status,
        "dietary_preferences": prefs,
        "days": days,
        "additional_notes": additional_notes,
    }


# ─── Font Registration for ReportLab (Unicode / INR ₹ support) ───────────────

_FONT_CONFIG: Optional[Tuple[str, str, bool]] = None


def _get_pdf_fonts() -> Tuple[str, str, bool]:
    """
    Registers a Unicode TrueType font supporting the Indian Rupee symbol (₹).
    Returns (regular_font_name, bold_font_name, supports_rupee).
    """
    global _FONT_CONFIG
    if _FONT_CONFIG is not None:
        return _FONT_CONFIG

    candidates = [
        # Windows system fonts
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf", "DietSenseSegoe", "DietSenseSegoeBold"),
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf", "DietSenseArial", "DietSenseArialBold"),
        # Linux / Docker common Unicode fonts
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DietSenseDejaVu", "DietSenseDejaVuBold"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "DietSenseLib", "DietSenseLibBold"),
    ]

    for reg_path, bold_path, reg_name, bold_name in candidates:
        if os.path.exists(reg_path):
            try:
                reg_font = TTFont(reg_name, reg_path)
                has_rupee = 0x20B9 in reg_font.face.charToGlyph
                if not has_rupee:
                    continue
                pdfmetrics.registerFont(reg_font)
                if os.path.exists(bold_path):
                    pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                else:
                    bold_name = reg_name
                _FONT_CONFIG = (reg_name, bold_name, True)
                return _FONT_CONFIG
            except Exception:
                continue

    _FONT_CONFIG = ("Helvetica", "Helvetica-Bold", False)
    return _FONT_CONFIG


class _NumberedCanvas(canvas.Canvas):
    """Canvas subclass that renders page numbers ('Page X of Y') and footers."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._font_regular = kwargs.pop("font_regular", "Helvetica")
        self._plan_date = kwargs.pop("plan_date", "")
        super().__init__(*args, **kwargs)
        self._saved_page_states: List[Dict[str, Any]] = []

    def showPage(self) -> None:
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(num_pages)
            super().showPage()
        super().save()

    def _draw_chrome(self, page_count: int) -> None:
        page_num = self._pageNumber
        width, height = A4
        self.saveState()
        # Subtle top header on pages 2+
        if page_num > 1:
            self.setStrokeColor(colors.HexColor("#D8E2DC"))
            self.setLineWidth(0.5)
            self.line(42, height - 34, width - 42, height - 34)
            self.setFont(self._font_regular, 8)
            self.setFillColor(colors.HexColor("#52615A"))
            self.drawString(42, height - 28, "DietSense — Meal Plan")
            if self._plan_date:
                self.drawRightString(width - 42, height - 28, f"Date: {self._plan_date}")

        # Footer with page numbers
        self.setStrokeColor(colors.HexColor("#D8E2DC"))
        self.setLineWidth(0.5)
        self.line(42, 36, width - 42, 36)
        self.setFont(self._font_regular, 8.5)
        self.setFillColor(colors.HexColor("#52615A"))
        self.drawString(42, 22, "Generated by DietSense — Adaptive AI Meal Planning System")
        self.drawRightString(width - 42, 22, f"Page {page_num} of {page_count}")
        self.restoreState()


def _pdf_safe(text: str, supports_rupee: bool) -> str:
    if not supports_rupee:
        text = text.replace("₹", "Rs. ")
    return xml_escape(text)


# ─── 1. PDF Export ────────────────────────────────────────────────────────────

def generate_meal_plan_pdf(plan_data: Dict[str, Any]) -> bytes:
    """Generates a structured, paginated, Unicode-safe PDF document from meal plan data."""
    normalized = normalize_meal_plan_for_export(plan_data)
    font_reg, font_bold, supports_rupee = _get_pdf_fonts()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=46,
        bottomMargin=48,
        title=f"DietSense Meal Plan - {normalized['generated_date']}",
        author="DietSense",
    )

    # Palette
    emerald_dark = colors.HexColor("#1B4332")
    emerald_mid = colors.HexColor("#2D6A4F")
    emerald_soft = colors.HexColor("#EDF6F0")
    border_col = colors.HexColor("#D8E2DC")
    text_main = colors.HexColor("#1F2933")
    text_muted = colors.HexColor("#52606D")
    warn_bg = colors.HexColor("#FFF8E1")
    warn_border = colors.HexColor("#F59E0B")
    warn_text = colors.HexColor("#92400E")

    base_styles = getSampleStyleSheet()
    style_brand = ParagraphStyle(
        "DSBrand",
        parent=base_styles["Normal"],
        fontName=font_bold,
        fontSize=10,
        textColor=colors.HexColor("#D8F3DC"),
        leading=13,
    )
    style_title = ParagraphStyle(
        "DSTitle",
        parent=base_styles["Title"],
        fontName=font_bold,
        fontSize=20,
        textColor=colors.white,
        leading=24,
        alignment=TA_LEFT,
        spaceAfter=2,
    )
    style_header_meta = ParagraphStyle(
        "DSHeaderMeta",
        parent=base_styles["Normal"],
        fontName=font_reg,
        fontSize=9.5,
        textColor=colors.HexColor("#E9F5EE"),
        leading=13,
    )
    style_h2 = ParagraphStyle(
        "DSH2",
        parent=base_styles["Heading2"],
        fontName=font_bold,
        fontSize=13,
        textColor=emerald_dark,
        leading=17,
        spaceBefore=10,
        spaceAfter=6,
    )
    style_slot_hdr = ParagraphStyle(
        "DSSlotHdr",
        parent=base_styles["Normal"],
        fontName=font_bold,
        fontSize=10.5,
        textColor=emerald_mid,
        leading=14,
    )
    style_meal_name = ParagraphStyle(
        "DSMealName",
        parent=base_styles["Normal"],
        fontName=font_bold,
        fontSize=12,
        textColor=text_main,
        leading=15,
        spaceAfter=2,
    )
    style_body = ParagraphStyle(
        "DSBody",
        parent=base_styles["Normal"],
        fontName=font_reg,
        fontSize=9.5,
        textColor=text_main,
        leading=13.5,
    )
    style_muted = ParagraphStyle(
        "DSMuted",
        parent=base_styles["Normal"],
        fontName=font_reg,
        fontSize=8.8,
        textColor=text_muted,
        leading=12,
    )
    style_tbl_hdr = ParagraphStyle(
        "DSTblHdr",
        parent=base_styles["Normal"],
        fontName=font_bold,
        fontSize=9,
        textColor=colors.white,
        leading=12,
    )
    style_tbl_cell = ParagraphStyle(
        "DSTblCell",
        parent=base_styles["Normal"],
        fontName=font_reg,
        fontSize=9,
        textColor=text_main,
        leading=12.5,
    )
    style_tbl_cell_right = ParagraphStyle(
        "DSTblCellRight",
        parent=style_tbl_cell,
        alignment=TA_RIGHT,
    )
    style_tbl_bold = ParagraphStyle(
        "DSTblBold",
        parent=style_tbl_cell,
        fontName=font_bold,
    )
    style_tbl_bold_right = ParagraphStyle(
        "DSTblBoldRight",
        parent=style_tbl_bold,
        alignment=TA_RIGHT,
    )

    avail_width = A4[0] - 84  # 511.27 pt
    story: List[Any] = []

    # ── A. Header ────────────────────────────────────────────────────────────
    meta_parts = [f"Generated Date: {normalized['generated_date']}"]
    if normalized["duration_label"]:
        meta_parts.append(f"Duration: {normalized['duration_label']}")
    if normalized["target_calories"]:
        meta_parts.append(f"Target: {_format_num(normalized['target_calories'])} kcal/day")

    header_rows = [
        [Paragraph(_pdf_safe("DIETSENSE  |  ADAPTIVE AI MEAL PLANNING", supports_rupee), style_brand)],
        [Paragraph(_pdf_safe("Meal Plan", supports_rupee), style_title)],
        [Paragraph(_pdf_safe("   •   ".join(meta_parts), supports_rupee), style_header_meta)],
    ]
    if normalized["dietary_preferences"]:
        pref_line = "Preferences: " + " | ".join(normalized["dietary_preferences"])
        header_rows.append([Paragraph(_pdf_safe(pref_line, supports_rupee), style_header_meta)])

    header_tbl = Table(header_rows, colWidths=[avail_width])
    header_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), emerald_dark),
        ("LEFTPADDING", (0, 0), (-1, -1), 16),
        ("RIGHTPADDING", (0, 0), (-1, -1), 16),
        ("TOPPADDING", (0, 0), (0, 0), 12),
        ("TOPPADDING", (0, 1), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -2), 2),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 12),
    ]))
    story.append(header_tbl)
    story.append(Spacer(1, 12))

    # ── B, C, D per Day ──────────────────────────────────────────────────────
    for day_idx, day in enumerate(normalized["days"]):
        if day_idx > 0:
            story.append(PageBreak())

        day_heading = day["label"] if normalized["is_multi_day"] else "Daily Meal Plan"
        story.append(Paragraph(_pdf_safe(day_heading, supports_rupee), style_h2))
        story.append(HRFlowable(width="100%", thickness=1, color=emerald_mid, spaceAfter=8))

        meals = day["meals"]
        if not meals:
            story.append(Paragraph(
                _pdf_safe("No meals are currently included in this meal plan.", supports_rupee),
                style_muted,
            ))
            story.append(Spacer(1, 10))
        else:
            for meal in meals:
                # Slot + Meal Title + Description (kept together)
                slot_title = meal["slot_label"].upper()
                if meal["time_slot"]:
                    slot_title += f"  ({meal['time_slot']})"

                head_block: List[Any] = [
                    Paragraph(_pdf_safe(slot_title, supports_rupee), style_slot_hdr),
                    Paragraph(_pdf_safe(meal["name"], supports_rupee), style_meal_name),
                ]
                if meal["description"]:
                    head_block.append(Paragraph(_pdf_safe(meal["description"], supports_rupee), style_body))

                # Meta chips line (Prep time, Cost)
                meta_items: List[str] = []
                if meal["total_prep_mins"] is not None:
                    meta_items.append(f"Prep Time: {_format_num(meal['total_prep_mins'])} mins")
                if meal["cost_formatted"]:
                    cost_note = meal["cost_formatted"]
                    if not meal["is_cost_complete"]:
                        cost_note += " (partial)"
                    meta_items.append(f"Estimated Cost: {cost_note}")
                if meta_items:
                    head_block.append(Spacer(1, 3))
                    head_block.append(Paragraph(_pdf_safe("   |   ".join(meta_items), supports_rupee), style_muted))

                # Nutrition strip table for the meal
                nutr_headers = [
                    Paragraph("Calories", style_tbl_hdr),
                    Paragraph("Protein", style_tbl_hdr),
                    Paragraph("Carbs", style_tbl_hdr),
                    Paragraph("Fat", style_tbl_hdr),
                ]
                nutr_vals = [
                    Paragraph(_pdf_safe(f"{_format_num(meal['calories'])} kcal" if meal["calories"] is not None else "—", supports_rupee), style_tbl_bold),
                    Paragraph(_pdf_safe(f"{_format_num(meal['protein_g'], 1)} g" if meal["protein_g"] is not None else "—", supports_rupee), style_tbl_bold),
                    Paragraph(_pdf_safe(f"{_format_num(meal['carbs_g'], 1)} g" if meal["carbs_g"] is not None else "—", supports_rupee), style_tbl_bold),
                    Paragraph(_pdf_safe(f"{_format_num(meal['fat_g'], 1)} g" if meal["fat_g"] is not None else "—", supports_rupee), style_tbl_bold),
                ]
                if meal["fiber_g"] is not None:
                    nutr_headers.append(Paragraph("Fiber", style_tbl_hdr))
                    nutr_vals.append(Paragraph(_pdf_safe(f"{_format_num(meal['fiber_g'], 1)} g", supports_rupee), style_tbl_bold))

                col_w = avail_width / len(nutr_headers)
                nutr_tbl = Table([nutr_headers, nutr_vals], colWidths=[col_w] * len(nutr_headers), repeatRows=1)
                nutr_tbl.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), emerald_mid),
                    ("BACKGROUND", (0, 1), (-1, 1), emerald_soft),
                    ("BOX", (0, 0), (-1, -1), 0.6, border_col),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, border_col),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]))
                head_block.append(Spacer(1, 5))
                head_block.append(nutr_tbl)
                story.append(KeepTogether(head_block))

                # Ingredients Table (wraps long ingredient lists & repeats header across pages)
                if meal["ingredients"]:
                    story.append(Spacer(1, 5))
                    ing_rows: List[List[Any]] = [[
                        Paragraph("Ingredient", style_tbl_hdr),
                        Paragraph("Quantity", style_tbl_hdr),
                    ]]
                    for ing in meal["ingredients"]:
                        ing_name = ing["name"]
                        if ing["note"]:
                            ing_name += f" ({ing['note']})"
                        ing_qty = ing["quantity"] or "As needed"
                        ing_rows.append([
                            Paragraph(_pdf_safe(ing_name, supports_rupee), style_tbl_cell),
                            Paragraph(_pdf_safe(ing_qty, supports_rupee), style_tbl_cell_right),
                        ])
                    ing_tbl = Table(ing_rows, colWidths=[avail_width * 0.65, avail_width * 0.35], repeatRows=1)
                    ing_tbl.setStyle(TableStyle([
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3A5A40")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAF9")]),
                        ("BOX", (0, 0), (-1, -1), 0.5, border_col),
                        ("INNERGRID", (0, 0), (-1, -1), 0.35, border_col),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]))
                    story.append(ing_tbl)

                story.append(Spacer(1, 12))

        # ── C. Daily Nutrition Summary ───────────────────────────────────────
        nutr_sum = day["nutrition"]
        sum_rows: List[List[Any]] = [
            [Paragraph("Nutrient", style_tbl_hdr), Paragraph("Daily Total", style_tbl_hdr)],
            [Paragraph("Total Calories", style_tbl_bold), Paragraph(_pdf_safe(f"{_format_num(nutr_sum['total_calories'])} kcal" if nutr_sum["total_calories"] is not None else "—", supports_rupee), style_tbl_bold_right)],
            [Paragraph("Total Protein", style_tbl_cell), Paragraph(_pdf_safe(f"{_format_num(nutr_sum['total_protein_g'], 1)} g" if nutr_sum["total_protein_g"] is not None else "—", supports_rupee), style_tbl_cell_right)],
            [Paragraph("Total Carbohydrates", style_tbl_cell), Paragraph(_pdf_safe(f"{_format_num(nutr_sum['total_carbs_g'], 1)} g" if nutr_sum["total_carbs_g"] is not None else "—", supports_rupee), style_tbl_cell_right)],
            [Paragraph("Total Fat", style_tbl_cell), Paragraph(_pdf_safe(f"{_format_num(nutr_sum['total_fat_g'], 1)} g" if nutr_sum["total_fat_g"] is not None else "—", supports_rupee), style_tbl_cell_right)],
        ]
        if nutr_sum["total_fiber_g"] is not None:
            sum_rows.append([
                Paragraph("Total Fiber", style_tbl_cell),
                Paragraph(_pdf_safe(f"{_format_num(nutr_sum['total_fiber_g'], 1)} g", supports_rupee), style_tbl_cell_right),
            ])

        sum_tbl = Table(sum_rows, colWidths=[avail_width * 0.65, avail_width * 0.35], repeatRows=1)
        sum_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), emerald_dark),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, emerald_soft]),
            ("BOX", (0, 0), (-1, -1), 0.6, border_col),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, border_col),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(KeepTogether([
            Paragraph(_pdf_safe("Daily Nutrition Summary", supports_rupee), style_h2),
            sum_tbl,
        ]))
        story.append(Spacer(1, 10))

        # ── D. Budget Summary (if pricing available) ─────────────────────────
        budget = day["budget"]
        if budget["has_pricing"]:
            b_rows: List[List[Any]] = [
                [Paragraph("Meal / Category", style_tbl_hdr), Paragraph("Estimated Cost", style_tbl_hdr)],
            ]
            for mc in budget["meal_costs"]:
                lbl = mc["slot_label"]
                if not mc["is_complete"]:
                    lbl += " (incomplete)"
                b_rows.append([
                    Paragraph(_pdf_safe(lbl, supports_rupee), style_tbl_cell),
                    Paragraph(_pdf_safe(mc["cost_formatted"], supports_rupee), style_tbl_cell_right),
                ])
            b_rows.append([
                Paragraph("Estimated Daily Total", style_tbl_bold),
                Paragraph(_pdf_safe(budget["daily_total_formatted"], supports_rupee), style_tbl_bold_right),
            ])
            if budget["selected_budget_label"]:
                b_rows.append([
                    Paragraph("Selected Budget", style_tbl_cell),
                    Paragraph(_pdf_safe(budget["selected_budget_label"], supports_rupee), style_tbl_cell_right),
                ])

            b_tbl = Table(b_rows, colWidths=[avail_width * 0.65, avail_width * 0.35], repeatRows=1)
            b_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), emerald_dark),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, emerald_soft]),
                ("BOX", (0, 0), (-1, -1), 0.6, border_col),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, border_col),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            b_block: List[Any] = [
                Paragraph(_pdf_safe("Budget Summary", supports_rupee), style_h2),
                b_tbl,
            ]
            if not budget["is_complete"] and budget["incomplete_slots"]:
                warn_msg = (
                    "Note: Cost estimate is incomplete. Pricing data was unavailable for: "
                    + ", ".join(budget["incomplete_slots"])
                    + "."
                )
                warn_tbl = Table([[Paragraph(_pdf_safe(warn_msg, supports_rupee), ParagraphStyle("WarnTxt", parent=style_muted, textColor=warn_text))]], colWidths=[avail_width])
                warn_tbl.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), warn_bg),
                    ("BOX", (0, 0), (-1, -1), 0.6, warn_border),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]))
                b_block.append(Spacer(1, 5))
                b_block.append(warn_tbl)

            story.append(KeepTogether(b_block))
            story.append(Spacer(1, 10))

        # ── E. Additional Information (instructions/notes if present) ────────
        meal_notes: List[Tuple[str, List[str]]] = []
        for meal in meals:
            combined = meal["instructions"] + meal["notes"]
            if combined:
                meal_notes.append((f"{meal['slot_label']}: {meal['name']}", combined))

        if meal_notes or normalized["additional_notes"]:
            add_block: List[Any] = [
                Paragraph(_pdf_safe("Additional Information & Preparation Notes", supports_rupee), style_h2),
            ]
            for note in normalized["additional_notes"]:
                add_block.append(Paragraph(_pdf_safe(f"• {note}", supports_rupee), style_body))
            for title_lbl, lines in meal_notes:
                add_block.append(Spacer(1, 4))
                add_block.append(Paragraph(_pdf_safe(title_lbl, supports_rupee), style_tbl_bold))
                for idx, step in enumerate(lines, start=1):
                    add_block.append(Paragraph(_pdf_safe(f"{idx}. {step}", supports_rupee), style_body))
            story.append(KeepTogether(add_block))

    doc.build(
        story,
        canvasmaker=lambda *args, **kwargs: _NumberedCanvas(
            *args, font_regular=font_reg, plan_date=normalized["generated_date"], **kwargs
        ),
    )
    return buffer.getvalue()


# ─── 2. Markdown Export ───────────────────────────────────────────────────────

def _md_escape(text: str) -> str:
    """Escapes Markdown control characters in dynamic text while keeping readability."""
    return text.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def generate_meal_plan_markdown(plan_data: Dict[str, Any]) -> str:
    """Generates clean, GitHub/Notion-ready Markdown from the normalized meal plan."""
    n = normalize_meal_plan_for_export(plan_data)
    lines: List[str] = [
        "# DietSense Meal Plan",
        "",
        f"**Generated Date:** {n['generated_date']}",
    ]
    if n["duration_label"]:
        lines.append(f"**Duration:** {n['duration_label']}")
    if n["dietary_preferences"]:
        lines.append(f"**Dietary Preferences:** {', '.join(n['dietary_preferences'])}")
    lines.append("")

    for day in n["days"]:
        if n["is_multi_day"]:
            lines.append(f"## {_md_escape(day['label'])}")
            lines.append("")

        for meal in day["meals"]:
            slot_hdr = f"### {meal['slot_label']}" if n["is_multi_day"] else f"## {meal['slot_label']}"
            meal_hdr = f"#### {_md_escape(meal['name'])}" if n["is_multi_day"] else f"### {_md_escape(meal['name'])}"
            lines.append(slot_hdr)
            lines.append("")
            lines.append(meal_hdr)
            lines.append("")
            if meal["description"]:
                lines.append(f"**Description:** {_md_escape(meal['description'])}")
                lines.append("")
            if meal["total_prep_mins"] is not None:
                lines.append(f"**Preparation Time:** {_format_num(meal['total_prep_mins'])} mins")
                lines.append("")
            if meal["ingredients"]:
                lines.append("**Ingredients:**")
                for ing in meal["ingredients"]:
                    qty_part = f" — {_md_escape(ing['quantity'])}" if ing["quantity"] else ""
                    lines.append(f"- {_md_escape(ing['name'])}{qty_part}")
                lines.append("")

            nutr_lines: List[str] = []
            if meal["calories"] is not None:
                nutr_lines.append(f"- Calories: {_format_num(meal['calories'])} kcal")
            if meal["protein_g"] is not None:
                nutr_lines.append(f"- Protein: {_format_num(meal['protein_g'], 1)} g")
            if meal["carbs_g"] is not None:
                nutr_lines.append(f"- Carbohydrates: {_format_num(meal['carbs_g'], 1)} g")
            if meal["fat_g"] is not None:
                nutr_lines.append(f"- Fat: {_format_num(meal['fat_g'], 1)} g")
            if meal["fiber_g"] is not None:
                nutr_lines.append(f"- Fiber: {_format_num(meal['fiber_g'], 1)} g")
            if nutr_lines:
                lines.append("**Nutrition:**")
                lines.extend(nutr_lines)
                lines.append("")

            if meal["cost_formatted"]:
                suffix = " (incomplete)" if not meal["is_cost_complete"] else ""
                lines.append(f"**Estimated Cost:** {meal['cost_formatted']}{suffix}")
                lines.append("")

        # Daily Nutrition Summary Table
        ns = day["nutrition"]
        lines.append("## Daily Nutrition Summary")
        lines.append("")
        lines.append("| Nutrient | Total |")
        lines.append("|---|---:|")
        if ns["total_calories"] is not None:
            lines.append(f"| Calories | {_format_num(ns['total_calories'])} kcal |")
        if ns["total_protein_g"] is not None:
            lines.append(f"| Protein | {_format_num(ns['total_protein_g'], 1)} g |")
        if ns["total_carbs_g"] is not None:
            lines.append(f"| Carbohydrates | {_format_num(ns['total_carbs_g'], 1)} g |")
        if ns["total_fat_g"] is not None:
            lines.append(f"| Fat | {_format_num(ns['total_fat_g'], 1)} g |")
        if ns["total_fiber_g"] is not None:
            lines.append(f"| Fiber | {_format_num(ns['total_fiber_g'], 1)} g |")
        lines.append("")

        # Budget Summary
        bs = day["budget"]
        if bs["has_pricing"]:
            lines.append("## Budget Summary")
            lines.append("")
            for mc in bs["meal_costs"]:
                inc = " (incomplete)" if not mc["is_complete"] else ""
                lines.append(f"- {mc['slot_label']}: {mc['cost_formatted']}{inc}")
            lines.append(f"- **Estimated Daily Total:** {bs['daily_total_formatted']}")
            if bs["selected_budget_label"]:
                lines.append(f"- **Selected Budget:** {bs['selected_budget_label']}")
            if not bs["is_complete"] and bs["incomplete_slots"]:
                lines.append(f"- *Incomplete cost estimate for: {', '.join(bs['incomplete_slots'])}*")
            lines.append("")

        # Additional Information
        meal_notes = [
            (f"{m['slot_label']}: {m['name']}", m["instructions"] + m["notes"])
            for m in day["meals"]
            if (m["instructions"] or m["notes"])
        ]
        if meal_notes or n["additional_notes"]:
            lines.append("## Additional Information")
            lines.append("")
            for note in n["additional_notes"]:
                lines.append(f"- {_md_escape(note)}")
            for lbl, steps in meal_notes:
                lines.append(f"### {_md_escape(lbl)}")
                for idx, st in enumerate(steps, start=1):
                    lines.append(f"{idx}. {_md_escape(st)}")
                lines.append("")

    return "\n".join(lines).strip() + "\n"


# ─── 3. WhatsApp / Plain-Text Export ──────────────────────────────────────────

def generate_meal_plan_whatsapp_text(plan_data: Dict[str, Any]) -> str:
    """
    Generates a clean, simple plain-text meal plan optimized for WhatsApp & .txt download.
    No Markdown syntax, no complex tables, no excessive emojis.
    """
    n = normalize_meal_plan_for_export(plan_data)
    sep = "------------------------"
    lines: List[str] = [
        "DIETSENSE - MY MEAL PLAN",
        "",
        f"Generated Date: {n['generated_date']}",
    ]
    if n["duration_label"]:
        lines.append(f"Duration: {n['duration_label']}")
    if n["dietary_preferences"]:
        lines.append(f"Preferences: {', '.join(n['dietary_preferences'])}")

    for day in n["days"]:
        if n["is_multi_day"]:
            lines.extend(["", sep, day["label"].upper()])

        for meal in day["meals"]:
            lines.extend(["", sep, "", meal["slot_label"].upper(), ""])
            lines.append(f"Meal: {meal['name']}")
            if meal["description"]:
                lines.append(f"Description: {meal['description']}")
            if meal["total_prep_mins"] is not None:
                lines.append(f"Prep Time: {_format_num(meal['total_prep_mins'])} mins")

            if meal["ingredients"]:
                lines.append("")
                lines.append("Ingredients:")
                for ing in meal["ingredients"]:
                    qty = f" - {ing['quantity']}" if ing["quantity"] else ""
                    lines.append(f"- {ing['name']}{qty}")

            nutr_parts: List[str] = []
            if meal["calories"] is not None:
                nutr_parts.append(f"Calories: {_format_num(meal['calories'])} kcal")
            if meal["protein_g"] is not None:
                nutr_parts.append(f"Protein: {_format_num(meal['protein_g'], 1)}g")
            if meal["carbs_g"] is not None:
                nutr_parts.append(f"Carbs: {_format_num(meal['carbs_g'], 1)}g")
            if meal["fat_g"] is not None:
                nutr_parts.append(f"Fat: {_format_num(meal['fat_g'], 1)}g")
            if meal["fiber_g"] is not None:
                nutr_parts.append(f"Fiber: {_format_num(meal['fiber_g'], 1)}g")
            if nutr_parts:
                lines.append("")
                lines.append("Nutrition:")
                lines.extend(nutr_parts)

            if meal["cost_formatted"]:
                lines.append("")
                inc = " (incomplete)" if not meal["is_cost_complete"] else ""
                lines.append(f"Estimated Cost: {meal['cost_formatted']}{inc}")

        # Daily Summary
        ns = day["nutrition"]
        lines.extend(["", sep, "", "DAILY SUMMARY", ""])
        if ns["total_calories"] is not None:
            lines.append(f"Total Calories: {_format_num(ns['total_calories'])} kcal")
        if ns["total_protein_g"] is not None:
            lines.append(f"Total Protein: {_format_num(ns['total_protein_g'], 1)}g")
        if ns["total_carbs_g"] is not None:
            lines.append(f"Total Carbs: {_format_num(ns['total_carbs_g'], 1)}g")
        if ns["total_fat_g"] is not None:
            lines.append(f"Total Fat: {_format_num(ns['total_fat_g'], 1)}g")
        if ns["total_fiber_g"] is not None:
            lines.append(f"Total Fiber: {_format_num(ns['total_fiber_g'], 1)}g")

        bs = day["budget"]
        if bs["has_pricing"]:
            lines.append("")
            for mc in bs["meal_costs"]:
                lines.append(f"{mc['slot_label']} Cost: {mc['cost_formatted']}")
            lines.append(f"Estimated Daily Cost: {bs['daily_total_formatted']}")
            if bs["selected_budget_label"]:
                lines.append(f"Selected Budget: {bs['selected_budget_label']}")
            if not bs["is_complete"] and bs["incomplete_slots"]:
                lines.append(f"Note: Incomplete cost estimate for {', '.join(bs['incomplete_slots'])}.")

    lines.extend(["", "Generated using DietSense."])
    return "\n".join(lines)
