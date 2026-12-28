# Feature Specification: Delta Auto-Update, A4 6-Tem Cutting Spacing, RBAC Admin Kanban & Kaizen Feedback

**Feature ID**: `001-delta-a4-rbac-kaizen`
**Status**: Approved (`implementation_plan.md`)
**Date**: 2026-11-17

## Requirements

1. **Delta Auto-Update & Installer Compatibility**
   - Reduce typical application update downloads over LAN (`\\fstvn01\...\release_update`) from ~151.4 MiB by splitting Python bytecode via PyInstaller `--noarchive`, removing unused third-party bloat (`PyQt5`, `pyarrow`, `pandas`, `matplotlib`, `pytest`), slimming `InPhieuHienVat_Launcher`, and using a Content-Addressed Store (`cas/sha256/<xx>/<sha256>.zlib`) + `manifests/` + `latest.delta.json`.
   - Maintain 100% backward compatibility with `v0.1.6–v0.1.18` via `latest.json` (`schema: 1`) + full `.phieuupdate`, and continue building `InPhieuHienVat_Setup_<ver>.exe` so both first-time installs and upgraded clients use delta updates on subsequent releases.
   - Verify SHA-256 of every reused local file and every downloaded CAS payload; automatically fall back to full `.phieuupdate` on delta failure; prune old `apps/<version>/` keeping `current` and `previous`.

2. **A4 (6-Slips) Cutting Gap Expansion & Sheet Preview**
   - Compact bottom empty boxes (`PD`, `Ca`, `Box No.`, `CAV No.`) in `template.pdf` (`y = 191.13..279.76 pt`) with crisp 4px outer borders strictly inside `EDI_TEMPLATE_CROP` (`y <= 258.76 pt`) so each slip height shrinks from `97.45 mm` (`276.24 pt`) to `90.00 mm` (`255.12 pt`) while preserving 100% of upper labels, `Line QC`/`Part QC` boxes, font size, Code 39 barcode, and exact QR code size (`100 × 100 pt` = `35.28 × 35.28 mm`).
   - Print `Mã hàng` (`item_code`) and `Tên hàng` (`item_name`) in bold (`Helvetica-Bold`, auto-fitting wide strings safely) so operators read part specs immediately.
   - Update default A4 (`210 × 297 mm`, `2 × 3`) layout to `5.00 mm` top/bottom margins, `4.65 mm` left/right margins, `8.50 mm` row gap, `8.00 mm` column gap; provide presets (including `10.00 mm` row gap) and custom mm inputs + full A4/Letter sheet preview in the UI.
   - Auto-migrate v1 `layout_config.json` coordinates to v2 cleanly.

3. **User Access Control, `5000PJ` Rules & Admin Kanban (`PC0575` Super Admin / `PC1097` Semi Admin)**
   - Gate main UI startup so only registered & `approved` users/PCs can open and use the app; auto-bind `PC0575` (`KTCT` - Super Admin, full access across `KTCT` & `CTLK` + `allow_manual_entry=True`) and `PC1097` (`CTLK` - Semi Admin, scoped strictly to `CTLK`).
   - Protect Admin Kanban with PBKDF2-HMAC-SHA256 PIN (`LocalPinVault`, max 3 attempts, no default PIN) and sync `user_access_registry.json` two-way atomically with LAN `_admin_registry`.
   - Enforce `5000PJ` auto-fill vs manual entry unambiguously: users with `5000PJ` access (e.g., `PC1097`) continue auto-resolving from `5000PJ`; `PC0575` (without `5000PJ`) and explicitly permitted accounts (`allow_manual_entry=True`) can enter manual data normally; accounts without `allow_manual_entry` are blocked from unverified manual edits outside `5000PJ`.
   - Harden `PORegistry._register_combos_impl()` with explicit `BEGIN IMMEDIATE` for SMB concurrency safety.

4. **Kaizen Proposal Submission, `PC0575` Ticket Dispatch & Email Clarification Thread**
   - Add UI tab `💡 Đề xuất Cải tiến` requiring sender email, recipient email (default `vinh.bd@dtvn.kyocera.com`), current situation, improvement proposal, and optional image attachments (browse / screenshot / paste).
   - Queue tickets atomically to LAN `feedback_queue/`, dispatch signals/tickets/nudges to `PC0575` (`aios-dieu-phoi/hop-thu/lan-desktop-pc0575/`), and detect unclear/incomplete descriptions (`can-lam-ro`) with AI/rule-based clarification questions + pre-built `Re:` email thread draft for Outlook/`.eml`.
