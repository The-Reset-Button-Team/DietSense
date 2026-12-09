# DietSense Database Schema Visualizer — README

## Overview

`docs/database_schema_visualizer.html` is a completely standalone, zero-dependency HTML/CSS/JavaScript dashboard for inspecting and comparing DietSense's **Local SQLite** and **Supabase PostgreSQL** database schemas.

## How to Open

1. Navigate to `docs/database_schema_visualizer.html` in your file explorer.
2. Double-click the file (or right-click → **Open with** → any modern browser such as Chrome, Edge, or Firefox).
3. No backend server, Node.js, build step, or internet/CDN connection is required.

## Features

- **Interactive ER Diagram**: Drag table cards to rearrange, scroll or use `+`/`−` buttons to zoom, drag the background to pan, and click any table card to open the **Table Detail Inspector**.
- **Database Switcher**: Toggle between **Local SQLite (13 tables)** and **Supabase PostgreSQL (7 tables)**.
- **Search & Filter**: Filter by table/column name, foreign keys, primary keys, or tables unique to the selected database.
- **SQLite vs Supabase Comparison**: Side-by-side table and column diff highlighting type differences, missing columns, and database-specific tables.
- **Relationship Explorer**: Lists all explicit foreign key relationships (`Source Table → Source Column → Referenced Table → Referenced Column`) with cardinality and `ON DELETE` rules.
- **Exports**: Download Schema Summary (JSON), Schema Comparison (JSON), Schema Report (Markdown), or use **Print View**.
