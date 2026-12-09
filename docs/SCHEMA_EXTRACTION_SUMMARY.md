# DietSense Schema Extraction Summary

**Extraction Date:** 2026-12-09

## 1. Local SQLite Schema

- **Status:** Verified from Source DDL
- **Database File:** `database/dietsense.db` was not present/initialized on disk at the time of inspection.
- **Sources Inspected:**
  - `backend/db/database.py` (`init_db()` — defines 12 application tables, indexes, foreign keys, and check constraints)
  - `scripts/load_db.py` (`load_foods()` — defines the `foods` catalog table)
- **Extracted Tables (13):** `users`, `auth_identities`, `profiles`, `meal_plans`, `meal_logs`, `feedback`, `pantry_items`, `sync_queue`, `sync_metadata`, `ai_interaction_logs`, `foods`, `food_prices`, `daily_featured_foods`.

## 2. Supabase PostgreSQL Schema

- **Status:** Migration-Derived (Live Database Unverified)
- **Unavailable Information:** No `.env` or `backend/.env` file with live Supabase credentials was present, so live PostgreSQL `information_schema` could not be queried.
- **Sources Inspected:**
  - `backend/db/migrations/003_app_tables.sql` (`public.profiles`, `public.meal_logs`, `public.pantry_items`, `public.app_feedback`, plus RLS policies)
  - `backend/db/migrations/004_auth_identities.py` (`public.auth_identities`)
  - `backend/db/migrations/006_food_prices.sql` (`public.food_prices`, plus RLS policy)
  - `backend/db/migrations/007_daily_featured_foods.sql` (`public.daily_featured_foods`)
- **Note:** `public.users` and `public.foods` are referenced by foreign keys in the migrations.
