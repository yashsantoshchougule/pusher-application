"""Automated verification suite for Pusher Web Application documentation, rules, and feature specs."""

from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
SUPPORTING = ROOT / "supporting files"
RULES = SUPPORTING / "rules"
TESTING = SUPPORTING / "testing"
PLANS = SUPPORTING / "plans"
FEATURES = SUPPORTING / "pusher features and details"
WALKTHROUGHS = SUPPORTING / "walkthroughs"

REQUIRED_FILES = [
    SUPPORTING / "103-things-before-shipping-to-production.pdf",
    SUPPORTING / "REFERENCE_AND_RULES_GUIDE.md",
    RULES / "operational_directive_research_and_verification.md",
    RULES / "architecture_and_standards.md",
    RULES / "memory_management.md",
    RULES / "safety_limits.md",
    RULES / "target_verification.md",
    RULES / "team_collaboration.md",
    RULES / "github_workflow.md",
    RULES / "production_readiness_103_clauses.md",
    TESTING / "README.md",
    TESTING / "unit" / "verify_docs_integrity.py",
    PLANS / "README.md",
    PLANS / "plan_web_application_foundation.md",
    PLANS / "plan_multipart_build_roadmap.md",
    PLANS / "plan_part1_persistence_and_migrations.md",
    WALKTHROUGHS / "README.md",
    FEATURES / "README.md",
    FEATURES / "01_auth_profile_and_multi_tenant_isolation.md",
    FEATURES / "02_target_verification_ssrf_and_pusher_guard.md",
    FEATURES / "03_load_engine_scaling_and_traffic_modes.md",
    FEATURES / "04_safety_circuit_breakers_and_emergency_stop.md",
    FEATURES / "05_telemetry_crash_diagnosis_reports_and_pdf.md",
    ROOT / ".agents" / "skills" / "enforcing-pusher-webapp-rules" / "SKILL.md",
]

REQUIRED_DIRS = [
    TESTING / "mocks",
    TESTING / "benchmarks",
    TESTING / "verification",
    TESTING / "unit",
]

LOCKED_HEX_TOKENS = ("#011425", "#242424", "#1F4959", "#5C7C89", "#FFFFFF")
LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)#?\s]+)(?:#[^)]*)?\)")
FORBIDDEN_PLACEHOLDERS = re.compile(r"\b(TODO|TBD|FIXME|PENDING_CHECK)\b")


def verify_all() -> list[str]:
    errors: list[str] = []

    for d in REQUIRED_DIRS:
        if not d.is_dir():
            errors.append(f"Missing directory: {d}")

    for f in REQUIRED_FILES:
        if not f.is_file():
            errors.append(f"Missing required file: {f}")

    # 1. Verify all 103 items (#1..#103) exist cleanly inside production_readiness_103_clauses.md
    clauses_file = RULES / "production_readiness_103_clauses.md"
    if clauses_file.is_file():
        clauses_text = clauses_file.read_text(encoding="utf-8")
        missing_nums = [
            num for num in range(1, 104)
            if not re.search(rf"\|\s*\*\*{num}\*\*\s*\|", clauses_text)
        ]
        if missing_nums:
            errors.append(f"production_readiness_103_clauses.md missing checklist numbers: {missing_nums}")

    # 2. Verify locked 5-color palette in operational directive and architecture standards
    for palette_file in (
        RULES / "operational_directive_research_and_verification.md",
        RULES / "architecture_and_standards.md",
    ):
        if palette_file.is_file():
            content = palette_file.read_text(encoding="utf-8")
            for hex_code in LOCKED_HEX_TOKENS:
                if hex_code not in content:
                    errors.append(f"{palette_file.name} missing palette token {hex_code}")

    # 3. Verify all Markdown links resolve and zero placeholders exist across project docs
    ignored_dirs = {".venv", "venv", "env", "node_modules", ".git", ".pytest_cache", "dist", "__pycache__"}
    for md_path in sorted(ROOT.rglob("*.md")):
        if any(part in ignored_dirs for part in md_path.relative_to(ROOT).parts):
            continue
        text = md_path.read_text(encoding="utf-8")
        match = FORBIDDEN_PLACEHOLDERS.search(text)
        if match:
            errors.append(f"Placeholder '{match.group(0)}' found in {md_path.relative_to(ROOT)}")

        for raw_target in LINK_PATTERN.findall(text):
            if raw_target.startswith(("http://", "https://", "mailto:", "file:///")):
                continue
            resolved = (md_path.parent / raw_target.replace("%20", " ")).resolve()
            if not resolved.exists():
                errors.append(
                    f"Broken link '{raw_target}' in {md_path.relative_to(ROOT)}"
                )

    return errors


if __name__ == "__main__":
    failures = verify_all()
    if failures:
        print("DOCUMENTATION VERIFICATION FAILED:")
        for item in failures:
            print(f" - {item}")
        sys.exit(1)
    print(f"VERIFIED OK: {len(REQUIRED_FILES)} files, 103 production clauses, 5 palette tokens, all links valid.")
