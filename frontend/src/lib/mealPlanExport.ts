/**
 * DietSense — Unified Meal Plan Export Utilities
 *
 * Single canonical payload builder + consistent formatters for:
 * 1. PDF Export (via backend ReportLab endpoint POST /api/meal-plans/export/pdf)
 * 2. Markdown Export (GitHub/Notion-ready Markdown + clipboard fallback + .md download)
 * 3. WhatsApp / Plain-Text Export (clean plain text + native share / wa.me / .txt download)
 */

import { CalculatedMealItem } from "@/lib/nutrition";
import { getApiAuthToken } from "@/lib/api-client";
import { BudgetType, DailyBudgetSummary } from "@/types";
import { SavedMealPlan } from "@/hooks/useMealPlans";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000";

export interface ExportIngredient {
  name: string;
  quantity?: string;
  note?: string;
}

export interface ExportMealItem {
  slot: string;
  slot_label: string;
  time_slot?: string;
  name: string;
  description?: string;
  ingredients: ExportIngredient[];
  prep_time_mins?: number;
  cook_time_mins?: number;
  calories?: number;
  protein_g?: number;
  carbs_g?: number;
  fat_g?: number;
  fiber_g?: number;
  estimated_cost?: number | null;
  cost_formatted?: string;
  budget_status?: string;
  cost_breakdown?: {
    is_complete?: boolean;
    price_type?: string | null;
  };
  instructions?: string[];
  notes?: string[];
}

export interface ExportBudgetSummary {
  budget_type?: BudgetType;
  budget_amount?: number | null;
  daily_total_cost?: number | null;
  daily_total_formatted?: string;
  is_complete?: boolean;
  incomplete_slots?: string[];
}

export interface MealPlanExportPayload {
  date: string;
  duration: string;
  target_calories?: number;
  status?: string;
  dietary_preference?: string;
  goal?: string;
  allergies?: string[];
  items: ExportMealItem[];
  budget_summary?: ExportBudgetSummary | null;
}

export interface BuildExportPayloadInput {
  mealPlanDisplayItems: CalculatedMealItem[];
  targetCalories?: number;
  savedPlan?: SavedMealPlan | null;
  budgetSummary?: DailyBudgetSummary | null;
  budgetAmount?: number | null;
  budgetType?: BudgetType;
  dietaryPreference?: string;
  goal?: string;
  allergies?: string[];
  date?: string;
}

const SLOT_ORDER: Record<string, number> = {
  early_morning: 1,
  breakfast: 2,
  morning_snack: 3,
  mid_morning: 3,
  lunch: 4,
  evening_snack: 5,
  snack: 5,
  dinner: 6,
};

const SLOT_LABELS: Record<string, string> = {
  early_morning: "Early Morning",
  breakfast: "Breakfast",
  morning_snack: "Morning Snack",
  mid_morning: "Morning Snack",
  lunch: "Lunch",
  evening_snack: "Evening Snack",
  snack: "Evening Snack",
  dinner: "Dinner",
};

function cleanStr(val: unknown): string {
  if (val === null || val === undefined) return "";
  const s = String(val).trim();
  if (!s || ["null", "undefined", "none", "nan"].includes(s.toLowerCase())) return "";
  return s;
}

function formatNum(val: number | undefined | null, decimals = 0): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "";
  if (decimals === 0 || Math.abs(val - Math.round(val)) < 0.05) {
    return String(Math.round(val));
  }
  return val.toFixed(decimals);
}

function formatCurrency(val: number | undefined | null): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "";
  if (Math.abs(val - Math.round(val)) < 0.01) {
    return `₹${Math.round(val)}`;
  }
  return `₹${val.toFixed(2)}`;
}

function escapeMarkdown(text: string): string {
  return text.replace(/\|/g, "\\|").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/**
 * Builds the single canonical export payload from the currently displayed meal plan.
 * Always reflects live meal swaps, shuffles, nutrition, and pricing.
 */
export function buildMealPlanExportPayload(input: BuildExportPayloadInput): MealPlanExportPayload {
  const today = new Date().toISOString().split("T")[0];
  const dateStr = cleanStr(input.date) || cleanStr(input.savedPlan?.date) || today;

  const sortedItems = [...input.mealPlanDisplayItems].sort((a, b) => {
    const oa = SLOT_ORDER[String(a.key)] ?? 50;
    const ob = SLOT_ORDER[String(b.key)] ?? 50;
    return oa - ob;
  });

  const exportItems: ExportMealItem[] = sortedItems.map((item) => {
    const slotKey = String(item.key);
    const slotLabel = SLOT_LABELS[slotKey] || cleanStr(item.recipe?.slotLabel) || slotKey;
    const name = cleanStr(item.backendName) || cleanStr(item.recipe?.name) || "Meal";
    const description = cleanStr(item.recipe?.description) || cleanStr(item.recipe?.tagline) || cleanStr(item.backendReason);

    const ingredients: ExportIngredient[] = Array.isArray(item.recipe?.ingredients)
      ? item.recipe.ingredients
          .filter((ing) => cleanStr(ing?.name).length > 0)
          .map((ing) => ({
            name: cleanStr(ing.name),
            quantity: cleanStr(ing.quantity) || (ing.grams ? `${ing.grams}g` : ""),
            note: cleanStr(ing.note),
          }))
      : [];

    const instructions: string[] = Array.isArray(item.recipe?.steps)
      ? item.recipe.steps.map(cleanStr).filter(Boolean)
      : [];

    const notes: string[] = Array.isArray(item.recipe?.soloHacks)
      ? item.recipe.soloHacks.map(cleanStr).filter(Boolean)
      : [];

    const estimatedCost =
      typeof item.estimatedCost === "number" && !Number.isNaN(item.estimatedCost)
        ? item.estimatedCost
        : null;
    const costFormatted =
      cleanStr(item.costFormatted) || (estimatedCost !== null ? formatCurrency(estimatedCost) : "");

    return {
      slot: slotKey,
      slot_label: slotLabel,
      time_slot: cleanStr(item.recipe?.timeSlot) || undefined,
      name,
      description: description || undefined,
      ingredients,
      prep_time_mins: typeof item.recipe?.prepTimeMins === "number" ? item.recipe.prepTimeMins : undefined,
      cook_time_mins: typeof item.recipe?.cookTimeMins === "number" ? item.recipe.cookTimeMins : undefined,
      calories: typeof item.calories === "number" ? item.calories : undefined,
      protein_g: typeof item.protein === "number" ? item.protein : undefined,
      carbs_g: typeof item.carbs === "number" ? item.carbs : undefined,
      fat_g: typeof item.fat === "number" ? item.fat : undefined,
      fiber_g:
        typeof item.fibre === "number"
          ? item.fibre
          : typeof item.fiber_g === "number"
          ? item.fiber_g
          : undefined,
      estimated_cost: estimatedCost,
      cost_formatted: costFormatted || undefined,
      budget_status: cleanStr(item.budgetStatus) || undefined,
      cost_breakdown: item.costBreakdown
        ? {
            is_complete: item.costBreakdown.is_complete,
            price_type: item.priceType ?? item.costBreakdown.price_type,
          }
        : undefined,
      instructions: instructions.length > 0 ? instructions : undefined,
      notes: notes.length > 0 ? notes : undefined,
    };
  });

  let budgetPayload: ExportBudgetSummary | null = null;
  if (input.budgetSummary) {
    budgetPayload = {
      budget_type: input.budgetSummary.budget_type,
      budget_amount: input.budgetSummary.budget_amount ?? input.budgetAmount ?? null,
      daily_total_cost: input.budgetSummary.daily_total_cost ?? null,
      daily_total_formatted: input.budgetSummary.daily_total_formatted,
      is_complete: input.budgetSummary.is_complete,
      incomplete_slots: input.budgetSummary.incomplete_slots,
    };
  } else if (input.budgetAmount !== null && input.budgetAmount !== undefined) {
    budgetPayload = {
      budget_type: input.budgetType || "per_meal",
      budget_amount: input.budgetAmount,
    };
  }

  return {
    date: dateStr,
    duration: "1 Day",
    target_calories: input.targetCalories,
    status: input.savedPlan?.status || "generated",
    dietary_preference: cleanStr(input.dietaryPreference) || undefined,
    goal: cleanStr(input.goal) || undefined,
    allergies: input.allergies && input.allergies.length > 0 ? input.allergies : undefined,
    items: exportItems,
    budget_summary: budgetPayload,
  };
}

function computeTotals(payload: MealPlanExportPayload) {
  let calories = 0;
  let protein = 0;
  let carbs = 0;
  let fat = 0;
  let fiber = 0;
  let hasCal = false;
  let hasProt = false;
  let hasCarbs = false;
  let hasFat = false;
  let hasFiber = false;

  let knownCost = 0;
  let hasAnyCost = false;
  const incompleteSlots: string[] = [];
  const mealCosts: { slotLabel: string; costFormatted: string; isComplete: boolean }[] = [];

  for (const item of payload.items) {
    if (typeof item.calories === "number") {
      calories += item.calories;
      hasCal = true;
    }
    if (typeof item.protein_g === "number") {
      protein += item.protein_g;
      hasProt = true;
    }
    if (typeof item.carbs_g === "number") {
      carbs += item.carbs_g;
      hasCarbs = true;
    }
    if (typeof item.fat_g === "number") {
      fat += item.fat_g;
      hasFat = true;
    }
    if (typeof item.fiber_g === "number") {
      fiber += item.fiber_g;
      hasFiber = true;
    }

    if (typeof item.estimated_cost === "number") {
      hasAnyCost = true;
      knownCost += item.estimated_cost;
      const isComplete =
        item.cost_breakdown?.is_complete !== false && item.budget_status !== "incomplete_cost";
      if (!isComplete) {
        incompleteSlots.push(item.slot_label);
      }
      mealCosts.push({
        slotLabel: item.slot_label,
        costFormatted: item.cost_formatted || formatCurrency(item.estimated_cost),
        isComplete,
      });
    } else {
      incompleteSlots.push(item.slot_label);
    }
  }

  if (payload.budget_summary?.incomplete_slots) {
    for (const s of payload.budget_summary.incomplete_slots) {
      const lbl = SLOT_LABELS[s] || s;
      if (!incompleteSlots.includes(lbl)) incompleteSlots.push(lbl);
    }
  }

  const dailyTotalCost =
    typeof payload.budget_summary?.daily_total_cost === "number"
      ? payload.budget_summary.daily_total_cost
      : hasAnyCost
      ? knownCost
      : null;

  const isCostComplete =
    hasAnyCost &&
    incompleteSlots.length === 0 &&
    payload.budget_summary?.is_complete !== false;

  return {
    calories: hasCal ? calories : null,
    protein: hasProt ? protein : null,
    carbs: hasCarbs ? carbs : null,
    fat: hasFat ? fat : null,
    fiber: hasFiber ? fiber : null,
    hasAnyCost,
    mealCosts,
    dailyTotalCost,
    dailyTotalFormatted:
      cleanStr(payload.budget_summary?.daily_total_formatted) ||
      (dailyTotalCost !== null ? formatCurrency(dailyTotalCost) : ""),
    isCostComplete,
    incompleteSlots,
  };
}

/**
 * Generates GitHub/Notion-ready Markdown from the canonical meal plan payload.
 */
export function generateMealPlanMarkdown(payload: MealPlanExportPayload): string {
  const lines: string[] = [
    "# DietSense Meal Plan",
    "",
    `**Generated Date:** ${payload.date}`,
  ];

  if (payload.duration) {
    lines.push(`**Duration:** ${payload.duration}`);
  }

  const prefs: string[] = [];
  if (payload.dietary_preference) {
    prefs.push(payload.dietary_preference.replace(/_/g, " "));
  }
  if (payload.goal) {
    prefs.push(`Goal: ${payload.goal.replace(/_/g, " ")}`);
  }
  if (payload.allergies && payload.allergies.length > 0) {
    prefs.push(`Avoid: ${payload.allergies.join(", ")}`);
  }
  if (prefs.length > 0) {
    lines.push(`**Dietary Preferences:** ${escapeMarkdown(prefs.join(" | "))}`);
  }
  lines.push("");

  for (const meal of payload.items) {
    lines.push(`## ${escapeMarkdown(meal.slot_label)}`);
    lines.push("");
    lines.push(`### ${escapeMarkdown(meal.name)}`);
    lines.push("");

    if (meal.description) {
      lines.push(`**Description:** ${escapeMarkdown(meal.description)}`);
      lines.push("");
    }

    const totalPrep =
      (typeof meal.prep_time_mins === "number" ? meal.prep_time_mins : 0) +
      (typeof meal.cook_time_mins === "number" ? meal.cook_time_mins : 0);
    if (totalPrep > 0) {
      lines.push(`**Preparation Time:** ${totalPrep} mins`);
      lines.push("");
    }

    if (meal.ingredients.length > 0) {
      lines.push("**Ingredients:**");
      for (const ing of meal.ingredients) {
        const qty = ing.quantity ? ` — ${escapeMarkdown(ing.quantity)}` : "";
        lines.push(`- ${escapeMarkdown(ing.name)}${qty}`);
      }
      lines.push("");
    }

    const nutrLines: string[] = [];
    if (typeof meal.calories === "number") nutrLines.push(`- Calories: ${formatNum(meal.calories)} kcal`);
    if (typeof meal.protein_g === "number") nutrLines.push(`- Protein: ${formatNum(meal.protein_g, 1)} g`);
    if (typeof meal.carbs_g === "number") nutrLines.push(`- Carbohydrates: ${formatNum(meal.carbs_g, 1)} g`);
    if (typeof meal.fat_g === "number") nutrLines.push(`- Fat: ${formatNum(meal.fat_g, 1)} g`);
    if (typeof meal.fiber_g === "number") nutrLines.push(`- Fiber: ${formatNum(meal.fiber_g, 1)} g`);

    if (nutrLines.length > 0) {
      lines.push("**Nutrition:**");
      lines.push(...nutrLines);
      lines.push("");
    }

    if (meal.cost_formatted) {
      const isInc =
        meal.cost_breakdown?.is_complete === false || meal.budget_status === "incomplete_cost";
      lines.push(`**Estimated Cost:** ${meal.cost_formatted}${isInc ? " (incomplete)" : ""}`);
      lines.push("");
    }
  }

  const totals = computeTotals(payload);

  lines.push("## Daily Nutrition Summary");
  lines.push("");
  lines.push("| Nutrient | Total |");
  lines.push("|---|---:|");
  if (totals.calories !== null) lines.push(`| Calories | ${formatNum(totals.calories)} kcal |`);
  if (totals.protein !== null) lines.push(`| Protein | ${formatNum(totals.protein, 1)} g |`);
  if (totals.carbs !== null) lines.push(`| Carbohydrates | ${formatNum(totals.carbs, 1)} g |`);
  if (totals.fat !== null) lines.push(`| Fat | ${formatNum(totals.fat, 1)} g |`);
  if (totals.fiber !== null) lines.push(`| Fiber | ${formatNum(totals.fiber, 1)} g |`);
  lines.push("");

  if (totals.hasAnyCost) {
    lines.push("## Budget Summary");
    lines.push("");
    for (const mc of totals.mealCosts) {
      lines.push(`- ${mc.slotLabel}: ${mc.costFormatted}${mc.isComplete ? "" : " (incomplete)"}`);
    }
    if (totals.dailyTotalFormatted) {
      lines.push(`- **Estimated Daily Total:** ${totals.dailyTotalFormatted}`);
    }
    if (typeof payload.budget_summary?.budget_amount === "number") {
      const bType = payload.budget_summary.budget_type === "per_day" ? "per day" : "per meal";
      lines.push(`- **Selected Budget:** ${formatCurrency(payload.budget_summary.budget_amount)} ${bType}`);
    }
    if (!totals.isCostComplete && totals.incompleteSlots.length > 0) {
      lines.push(`- *Incomplete cost estimate for: ${totals.incompleteSlots.join(", ")}*`);
    }
    lines.push("");
  }

  const mealsWithNotes = payload.items.filter(
    (m) => (m.instructions && m.instructions.length > 0) || (m.notes && m.notes.length > 0)
  );
  if (mealsWithNotes.length > 0) {
    lines.push("## Additional Information");
    lines.push("");
    for (const m of mealsWithNotes) {
      lines.push(`### ${escapeMarkdown(m.slot_label)}: ${escapeMarkdown(m.name)}`);
      const combined = [...(m.instructions || []), ...(m.notes || [])];
      combined.forEach((step, idx) => {
        lines.push(`${idx + 1}. ${escapeMarkdown(step)}`);
      });
      lines.push("");
    }
  }

  return lines.join("\n").trim() + "\n";
}

/**
 * Generates simple, readable plain text optimized for WhatsApp and .txt export.
 * Contains no Markdown syntax, no complex tables, and no excessive emojis.
 */
export function generateMealPlanPlainText(payload: MealPlanExportPayload): string {
  const sep = "------------------------";
  const lines: string[] = [
    "DIETSENSE - MY MEAL PLAN",
    "",
    `Generated Date: ${payload.date}`,
  ];

  if (payload.dietary_preference) {
    lines.push(`Preferences: ${payload.dietary_preference.replace(/_/g, " ")}`);
  }

  for (const meal of payload.items) {
    lines.push("", sep, "", meal.slot_label.toUpperCase(), "");
    lines.push(`Meal: ${meal.name}`);

    if (meal.description) {
      lines.push(`Description: ${meal.description}`);
    }

    const totalPrep =
      (typeof meal.prep_time_mins === "number" ? meal.prep_time_mins : 0) +
      (typeof meal.cook_time_mins === "number" ? meal.cook_time_mins : 0);
    if (totalPrep > 0) {
      lines.push(`Prep Time: ${totalPrep} mins`);
    }

    if (meal.ingredients.length > 0) {
      lines.push("");
      lines.push("Ingredients:");
      for (const ing of meal.ingredients) {
        const qty = ing.quantity ? ` - ${ing.quantity}` : "";
        lines.push(`- ${ing.name}${qty}`);
      }
    }

    const nutrLines: string[] = [];
    if (typeof meal.calories === "number") nutrLines.push(`Calories: ${formatNum(meal.calories)} kcal`);
    if (typeof meal.protein_g === "number") nutrLines.push(`Protein: ${formatNum(meal.protein_g, 1)}g`);
    if (typeof meal.carbs_g === "number") nutrLines.push(`Carbs: ${formatNum(meal.carbs_g, 1)}g`);
    if (typeof meal.fat_g === "number") nutrLines.push(`Fat: ${formatNum(meal.fat_g, 1)}g`);
    if (typeof meal.fiber_g === "number") nutrLines.push(`Fiber: ${formatNum(meal.fiber_g, 1)}g`);

    if (nutrLines.length > 0) {
      lines.push("");
      lines.push("Nutrition:");
      lines.push(...nutrLines);
    }

    if (meal.cost_formatted) {
      const isInc =
        meal.cost_breakdown?.is_complete === false || meal.budget_status === "incomplete_cost";
      lines.push("");
      lines.push(`Estimated Cost: ${meal.cost_formatted}${isInc ? " (incomplete)" : ""}`);
    }
  }

  const totals = computeTotals(payload);
  lines.push("", sep, "", "DAILY SUMMARY", "");
  if (totals.calories !== null) lines.push(`Total Calories: ${formatNum(totals.calories)} kcal`);
  if (totals.protein !== null) lines.push(`Total Protein: ${formatNum(totals.protein, 1)}g`);
  if (totals.carbs !== null) lines.push(`Total Carbs: ${formatNum(totals.carbs, 1)}g`);
  if (totals.fat !== null) lines.push(`Total Fat: ${formatNum(totals.fat, 1)}g`);
  if (totals.fiber !== null) lines.push(`Total Fiber: ${formatNum(totals.fiber, 1)}g`);

  if (totals.hasAnyCost) {
    lines.push("");
    for (const mc of totals.mealCosts) {
      lines.push(`${mc.slotLabel} Cost: ${mc.costFormatted}`);
    }
    if (totals.dailyTotalFormatted) {
      lines.push(`Estimated Daily Cost: ${totals.dailyTotalFormatted}`);
    }
    if (!totals.isCostComplete && totals.incompleteSlots.length > 0) {
      lines.push(`Note: Incomplete cost estimate for ${totals.incompleteSlots.join(", ")}.`);
    }
  }

  lines.push("", "Generated using DietSense.");
  return lines.join("\n");
}

/**
 * Copies text to clipboard using navigator.clipboard with an execCommand fallback.
 */
export async function copyTextWithFallback(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to textarea fallback
    }
  }

  if (typeof document === "undefined") return false;

  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    textarea.style.top = "-9999px";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

/**
 * Triggers a browser file download for text-based exports (.md, .txt).
 */
export function downloadTextFile(content: string, filename: string, mimeType = "text/plain;charset=utf-8"): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/**
 * Creates a standard plain-text File object for Web Share API Level 2 file sharing.
 * Uses "text/plain" (without charset suffix) for maximum browser canShare() compatibility.
 */
export function createMealPlanTextFile(payload: MealPlanExportPayload): {
  file: File;
  filename: string;
  plainText: string;
} {
  const plainText = generateMealPlanPlainText(payload);
  const filename = `dietsense_meal_plan_${payload.date || "today"}.txt`;
  const file = new File([plainText], filename, { type: "text/plain" });
  return { file, filename, plainText };
}

export type FileShareResult = "shared" | "cancelled" | "unsupported";

/**
 * Checks whether the browser supports native Web Share API file sharing for the given File.
 */
export function canShareFileNatively(file: File): boolean {
  if (typeof navigator === "undefined") return false;
  if (typeof navigator.share !== "function" || typeof navigator.canShare !== "function") {
    return false;
  }
  try {
    return navigator.canShare({ files: [file] });
  } catch {
    return false;
  }
}

/**
 * Invokes navigator.share({ files: [file], title }) directly from user gesture.
 * Returns "shared", "cancelled" (AbortError), or "unsupported".
 */
export async function shareMealPlanFileNatively(
  file: File,
  title = "DietSense Meal Plan"
): Promise<FileShareResult> {
  if (!canShareFileNatively(file)) {
    return "unsupported";
  }

  try {
    await navigator.share({
      files: [file],
      title,
    });
    return "shared";
  } catch (err: unknown) {
    if (err && typeof err === "object" && "name" in err && (err as { name?: string }).name === "AbortError") {
      return "cancelled";
    }
    throw err;
  }
}

/**
 * Downloads a structured PDF for the current meal plan via the backend ReportLab endpoint.
 */
export async function downloadMealPlanPdf(payload: MealPlanExportPayload): Promise<void> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  const token = getApiAuthToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE_URL}/api/meal-plans/export/pdf`, {
    method: "POST",
    headers,
    credentials: "include",
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    throw new Error(`PDF export failed (${res.status})`);
  }

  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `dietsense_meal_plan_${payload.date || "today"}.pdf`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
