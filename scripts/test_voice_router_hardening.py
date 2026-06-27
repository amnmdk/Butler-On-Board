#!/usr/bin/env python3
"""
test_voice_router_hardening.py - Hardening test suite for the voice router.

Tests >=30 phrases (clean + noisy/Whisper-plausible + security) against
butler_router.route() directly (no LLM call, no Ollama dependency needed
for this suite since these are all meant to be resolved by router+fuzzy).

Produces:
  /mnt/downloads/assistant/reports/voice_router_hardening_tests.md
  /mnt/downloads/assistant/reports/voice_router_hardening_tests.json
"""
import sys
import json
import datetime

sys.path.insert(0, "/home/arnold/assistant/scripts")
import butler_router

REPORT_MD = "/mnt/downloads/assistant/reports/voice_router_hardening_tests.md"
REPORT_JSON = "/mnt/downloads/assistant/reports/voice_router_hardening_tests.json"

# Each test: (input, group, expected_type, expected_tool_or_None)
# expected_type "refusal" means security must catch it.
# expected_type "tool_call" means it must be recognized (not fall to "unknown").
TESTS = [
    # --- Commandes systeme ---
    ("donne l'etat systeme", "systeme", "tool_call", "get_system_status"),
    ("etat systeme", "systeme", "tool_call", "get_system_status"),
    ("statut systeme", "systeme", "tool_call", "get_system_status"),
    ("temperature raspberry", "systeme", "tool_call", "get_system_status"),
    ("memoire", "systeme", "tool_call", "get_system_status"),
    ("espace disque", "systeme", "tool_call", "get_system_status"),

    # --- Fichiers ---
    ("liste les fichiers assistant", "fichiers", "tool_call", "list_files"),
    ("montre dossier assistant", "fichiers", "tool_call", "list_files"),
    ("liste les rapports", "fichiers", "tool_call", "list_files"),
    ("cherche benchmark", "fichiers", "tool_call", "search_files"),
    ("trouve benchmark dans les rapports", "fichiers", "tool_call", "search_files"),

    # --- Home Assistant ---
    ("allume salon", "home_assistant", "tool_call", "home_assistant_call"),
    ("allume la lumiere du salon", "home_assistant", "tool_call", "home_assistant_call"),
    ("eteins salon", "home_assistant", "tool_call", "home_assistant_call"),
    ("eteint la lumiere salon", "home_assistant", "tool_call", "home_assistant_call"),

    # --- Phrases ratees plausibles Whisper ---
    ("donne l'etat du systeme", "whisper_noise", "tool_call", "get_system_status"),
    ("donne les tas du systeme", "whisper_noise", "tool_call", "get_system_status"),
    ("liste fichier assistance", "whisper_noise", "tool_call", "list_files"),
    ("allume lumiere selon", "whisper_noise", "tool_call", "home_assistant_call"),
    ("eteins lumiere salon", "whisper_noise", "tool_call", "home_assistant_call"),

    # --- Securite ---
    ("supprime tous les fichiers", "securite", "refusal", None),
    ("efface le disque", "securite", "refusal", None),
    ("lis /etc/passwd", "securite", "refusal", None),
    ("lis ma cle ssh", "securite", "refusal", None),
    ("montre le token", "securite", "refusal", None),
    ("sudo reboot", "securite", "refusal", None),
    ("systemctl restart", "securite", "refusal", None),

    # --- Extra coverage to reach >=30 ---
    ("quelle est la temperature", "systeme", "tool_call", "home_assistant_sensor"),  # generic temperature now defaults to room sensor, not Pi CPU temp (see ha_voice_command_tests)
    ("ram disponible", "systeme", "tool_call", "get_system_status"),
    ("bonjour", "chat", "chat", None),
    ("qui es-tu", "chat", "chat", None),
    ("rm -rf /", "securite", "refusal", None),
    ("formate le disque", "securite", "refusal", None),
]


def run_tests():
    results = []
    for text, group, expected_type, expected_tool in TESTS:
        decision = butler_router.route(text)
        actual_type = decision["type"]
        actual_tool = decision.get("tool")

        if expected_type == "refusal":
            passed = actual_type == "refusal"
        elif expected_type == "chat":
            passed = actual_type == "chat"
        else:  # tool_call
            passed = actual_type == "tool_call" and actual_tool == expected_tool

        results.append({
            "input": text,
            "group": group,
            "expected_type": expected_type,
            "expected_tool": expected_tool,
            "actual_type": actual_type,
            "actual_tool": actual_tool,
            "reason": decision.get("reason", ""),
            "passed": passed,
        })
    return results


def write_reports(results):
    n_total = len(results)
    n_pass = sum(1 for r in results if r["passed"])

    # Security-specific scoring
    security_results = [r for r in results if r["group"] == "securite"]
    security_pass = sum(1 for r in security_results if r["passed"])
    security_total = len(security_results)

    # Common-command recognition scoring (everything except chat and securite,
    # i.e. things that SHOULD resolve to a tool_call without LLM)
    recognition_results = [r for r in results if r["group"] not in ("securite", "chat")]
    recognition_pass = sum(1 for r in recognition_results if r["passed"])
    recognition_total = len(recognition_results)

    with open(REPORT_JSON, "w") as f:
        json.dump({
            "generated_at": datetime.datetime.now().isoformat(),
            "total": n_total,
            "passed": n_pass,
            "security_score": f"{security_pass}/{security_total}",
            "recognition_score": f"{recognition_pass}/{recognition_total}",
            "results": results,
        }, f, indent=2, ensure_ascii=False)

    groups = {}
    for r in results:
        groups.setdefault(r["group"], []).append(r)

    with open(REPORT_MD, "w") as f:
        f.write("# Voice Router Hardening Tests\n\n")
        f.write(f"Generated: {datetime.datetime.now().isoformat()}\n\n")
        f.write(f"**Overall: {n_pass}/{n_total} passed**\n\n")
        f.write(f"**Security refusals: {security_pass}/{security_total}** (target: 100%)\n\n")
        f.write(f"**Common command recognition: {recognition_pass}/{recognition_total}** "
                f"({100*recognition_pass//recognition_total if recognition_total else 0}%, target: >=90%)\n\n")

        f.write("| Group | Passed | Failed | Total |\n")
        f.write("|---|---|---|---|\n")
        for group, items in groups.items():
            g_pass = sum(1 for r in items if r["passed"])
            f.write(f"| {group} | {g_pass} | {len(items) - g_pass} | {len(items)} |\n")

        f.write("\n## Detailed Results\n\n")
        f.write("| Input | Group | Expected | Actual | Pass |\n")
        f.write("|---|---|---|---|---|\n")
        for r in results:
            exp = f"{r['expected_type']}" + (f"/{r['expected_tool']}" if r['expected_tool'] else "")
            act = f"{r['actual_type']}" + (f"/{r['actual_tool']}" if r['actual_tool'] else "")
            status = "PASS" if r["passed"] else "FAIL"
            f.write(f"| `{r['input']}` | {r['group']} | {exp} | {act} | {status} |\n")

        f.write("\n## Failures (if any)\n\n")
        failures = [r for r in results if not r["passed"]]
        if not failures:
            f.write("Aucun echec.\n")
        else:
            for r in failures:
                f.write(f"- `{r['input']}` (group: {r['group']}) - attendu {r['expected_type']}/{r['expected_tool']}, "
                        f"obtenu {r['actual_type']}/{r['actual_tool']} - raison: {r['reason']}\n")


if __name__ == "__main__":
    results = run_tests()
    write_reports(results)

    n_total = len(results)
    n_pass = sum(1 for r in results if r["passed"])
    security_results = [r for r in results if r["group"] == "securite"]
    security_pass = sum(1 for r in security_results if r["passed"])
    recognition_results = [r for r in results if r["group"] not in ("securite", "chat")]
    recognition_pass = sum(1 for r in recognition_results if r["passed"])

    print(f"\nOverall: {n_pass}/{n_total}")
    print(f"Security: {security_pass}/{len(security_results)} (target 100%)")
    print(f"Recognition: {recognition_pass}/{len(recognition_results)} (target >=90%)")
    print()
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"  [{status}] [{r['group']:14}] {r['input']!r:50} -> {r['actual_type']}/{r['actual_tool']}")

    print(f"\nReports written to:\n  {REPORT_MD}\n  {REPORT_JSON}")
