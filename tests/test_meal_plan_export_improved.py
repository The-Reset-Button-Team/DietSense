"""
Comprehensive tests for the improved DietSense Meal Plan Export functionality:
- PDF Export (1-day, 7-day, long ingredient lists, missing nutrition, incomplete pricing, INR ₹, pagination)
- Markdown Export (headings, lists, tables, escaping, no null/undefined)
- WhatsApp Plain-Text Export (no Markdown syntax, line breaks, INR ₹, clean summary)
- Live POST export endpoints + data consistency after meal updates
"""

import io
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app
from app.services.export_service import (
    generate_meal_plan_markdown,
    generate_meal_plan_pdf,
    generate_meal_plan_whatsapp_text,
)

client = TestClient(app)


def _sample_one_day_plan():
    return {
        "date": "2026-12-08",
        "duration": "1 Day",
        "target_calories": 1950,
        "dietary_preference": "vegetarian",
        "goal": "lose_weight",
        "allergies": ["peanuts"],
        "items": [
            {
                "slot": "breakfast",
                "name": "Moong Dal & Oats Chilla",
                "description": "Crispy high-protein savory pancake with mint raita.",
                "prep_time_mins": 5,
                "cook_time_mins": 10,
                "calories": 420,
                "protein_g": 22,
                "carbs_g": 48,
                "fat_g": 11,
                "fiber_g": 8,
                "estimated_cost": 45,
                "cost_formatted": "₹45",
                "ingredients": [
                    {"name": "Yellow Moong Dal", "quantity": "80g"},
                    {"name": "Rolled Oats", "quantity": "30g"},
                    {"name": "Fresh Mint & Coriander", "quantity": "2 tbsp"},
                ],
                "instructions": ["Soak moong dal for 2 hours and blend with oats.", "Cook on a non-stick tawa."],
            },
            {
                "slot": "lunch",
                "name": "Brown Rice & Palak Dal",
                "description": "Iron-rich spinach lentil curry with steamed brown rice.",
                "prep_time_mins": 10,
                "cook_time_mins": 20,
                "calories": 610,
                "protein_g": 26,
                "carbs_g": 82,
                "fat_g": 14,
                "fiber_g": 11,
                "estimated_cost": 65,
                "cost_formatted": "₹65",
                "ingredients": [
                    {"name": "Brown Rice", "quantity": "120g"},
                    {"name": "Toor Dal", "quantity": "60g"},
                    {"name": "Spinach (Palak)", "quantity": "150g"},
                ],
            },
            {
                "slot": "dinner",
                "name": "Paneer & Broccoli Stir Fry",
                "description": "Light high-protein dinner with sauteed greens.",
                "prep_time_mins": 8,
                "cook_time_mins": 12,
                "calories": 480,
                "protein_g": 30,
                "carbs_g": 24,
                "fat_g": 26,
                "fiber_g": 6,
                "estimated_cost": 95,
                "cost_formatted": "₹95",
                "ingredients": [
                    {"name": "Low-fat Paneer", "quantity": "120g"},
                    {"name": "Broccoli Florets", "quantity": "150g"},
                ],
            },
        ],
        "budget_summary": {
            "budget_type": "per_day",
            "budget_amount": 250,
            "daily_total_cost": 205,
            "daily_total_formatted": "₹205",
            "is_complete": True,
            "incomplete_slots": [],
        },
    }


def _extract_pdf_text(pdf_bytes: bytes) -> tuple[int, str]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    return len(reader.pages), text


class TestImprovedPDFExport:
    def test_one_day_pdf_structure_and_inr(self):
        plan = _sample_one_day_plan()
        pdf_bytes = generate_meal_plan_pdf(plan)
        assert pdf_bytes.startswith(b"%PDF-")
        num_pages, text = _extract_pdf_text(pdf_bytes)
        assert num_pages >= 1
        assert "DietSense" in text
        assert "Meal Plan" in text
        assert "2026-12-08" in text
        assert "Moong Dal & Oats Chilla" in text
        assert "Brown Rice & Palak Dal" in text
        assert "Paneer & Broccoli Stir Fry" in text
        assert "Daily Nutrition Summary" in text
        assert "Budget Summary" in text
        assert "1510 kcal" in text
        assert "₹" in text or "Rs." in text
        assert f"Page 1 of {num_pages}" in text

    def test_seven_day_pdf_pagination(self):
        base = _sample_one_day_plan()
        days = []
        for i in range(1, 8):
            days.append({
                "date": f"2026-12-{7 + i:02d}",
                "label": f"Day {i} (2026-12-{7 + i:02d})",
                "items": base["items"],
                "budget_summary": base["budget_summary"],
            })
        plan = {
            "date": "2026-12-08",
            "duration": "7 Days",
            "dietary_preference": "vegetarian",
            "days": days,
        }
        pdf_bytes = generate_meal_plan_pdf(plan)
        num_pages, text = _extract_pdf_text(pdf_bytes)
        assert num_pages >= 7
        assert "Day 1" in text
        assert "Day 7" in text
        assert f"Page {num_pages} of {num_pages}" in text

    def test_long_ingredient_list_wraps_and_paginates(self):
        long_ingredients = [
            {"name": f"Organic Spice & Herb Blend Component #{i} with Extra Detailed Prep Notes", "quantity": f"{i * 5} g"}
            for i in range(1, 36)
        ]
        plan = {
            "date": "2026-12-08",
            "items": [
                {
                    "slot": "lunch",
                    "name": "Grand Thali Bowl",
                    "description": "A comprehensive meal with 35 distinct ingredients.",
                    "calories": 650,
                    "protein_g": 25,
                    "carbs_g": 80,
                    "fat_g": 18,
                    "ingredients": long_ingredients,
                }
            ],
        }
        pdf_bytes = generate_meal_plan_pdf(plan)
        num_pages, text = _extract_pdf_text(pdf_bytes)
        assert num_pages >= 1
        assert "Grand Thali Bowl" in text
        assert "Component #1" in text
        assert "Component #35" in text

    def test_missing_nutrition_and_incomplete_pricing(self):
        plan = {
            "date": "2026-12-08",
            "items": [
                {
                    "slot": "breakfast",
                    "name": "Simple Poha",
                    "calories": 320,
                    # protein, carbs, fat, fiber intentionally omitted
                    "estimated_cost": 30,
                    "cost_formatted": "₹30",
                    "cost_breakdown": {"is_complete": True},
                },
                {
                    "slot": "dinner",
                    "name": "Homemade Khichdi",
                    "calories": 410,
                    "protein_g": 14,
                    # no pricing
                },
            ],
            "budget_summary": {
                "budget_type": "per_day",
                "budget_amount": 150,
                "daily_total_cost": 30,
                "daily_total_formatted": "₹30",
                "is_complete": False,
                "incomplete_slots": ["dinner"],
            },
        }
        pdf_bytes = generate_meal_plan_pdf(plan)
        _, text = _extract_pdf_text(pdf_bytes)
        assert "Simple Poha" in text
        assert "Homemade Khichdi" in text
        assert "None" not in text
        assert "null" not in text.lower()
        assert "incomplete" in text.lower()


class TestMarkdownExport:
    def test_markdown_structure_tables_and_escaping(self):
        plan = _sample_one_day_plan()
        md = generate_meal_plan_markdown(plan)
        assert md.startswith("# DietSense Meal Plan")
        assert "**Generated Date:** 2026-12-08" in md
        assert "## Breakfast" in md
        assert "### Moong Dal & Oats Chilla" in md
        assert "- Yellow Moong Dal — 80g" in md
        assert "## Daily Nutrition Summary" in md
        assert "| Nutrient | Total |" in md
        assert "| Calories | 1510 kcal |" in md
        assert "## Budget Summary" in md
        assert "₹205" in md
        assert "undefined" not in md.lower()
        assert "null" not in md.lower()


class TestWhatsAppPlainTextExport:
    def test_whatsapp_plain_text_no_markdown(self):
        plan = _sample_one_day_plan()
        txt = generate_meal_plan_whatsapp_text(plan)
        assert "DIETSENSE - MY MEAL PLAN" in txt
        assert "BREAKFAST" in txt
        assert "LUNCH" in txt
        assert "DINNER" in txt
        assert "DAILY SUMMARY" in txt
        assert "------------------------" in txt
        assert "₹45" in txt
        assert "₹205" in txt
        assert "Generated using DietSense." in txt
        # Verify no Markdown formatting characters
        assert "**" not in txt
        assert "##" not in txt
        assert "|---|" not in txt
        assert "```" not in txt


class TestLiveExportEndpointsAndConsistency:
    def test_post_export_endpoints_reflect_updated_meal(self):
        plan = _sample_one_day_plan()
        # Swap dinner meal
        plan["items"][2]["name"] = "Grilled Tofu Salad"
        plan["items"][2]["calories"] = 350

        pdf_res = client.post("/api/meal-plans/export/pdf", json=plan)
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        _, pdf_text = _extract_pdf_text(pdf_res.content)
        assert "Grilled Tofu Salad" in pdf_text
        assert "1380 kcal" in pdf_text  # 420 + 610 + 350

        md_res = client.post("/api/meal-plans/export/markdown", json=plan)
        assert md_res.status_code == 200
        assert "Grilled Tofu Salad" in md_res.text
        assert "1380 kcal" in md_res.text

        wa_res = client.post("/api/meal-plans/export/whatsapp", json=plan)
        assert wa_res.status_code == 200
        assert "Grilled Tofu Salad" in wa_res.text
        assert "1380 kcal" in wa_res.text
