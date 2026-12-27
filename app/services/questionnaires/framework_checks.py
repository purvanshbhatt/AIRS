"""
Live checks per framework.

Groups the answers of the insurance pack (``insurance_answers.build_pack``) by
the requirement each one supports. No new evidence and no new rules: the same
answer, source and time, seen from the framework's side. A check supports a
requirement; it never proves compliance with it.

References were read on 2026-12-27 at 45 CFR 164.308 and 164.312 (the rule in
force, not the proposed amendments) and in the NIST CSF 2.0 core.
"""
from __future__ import annotations

from typing import Any, Dict, List

SUPPORTED = "supported"
PARTLY = "partly_supported"
ATTENTION = "needs_attention"
NOT_VERIFIED = "not_verified"

DISCLAIMER = (
    "These checks support the requirements listed. They do not mean you are compliant. Requirements that need "
    "people or documents, such as risk analysis, policies, training and contracts, are not listed here."
)

# requirements: (reference, plain title, ids of the live checks that support it)
FRAMEWORKS: List[Dict[str, Any]] = [
    {
        "id": "hipaa_security_rule",
        "name": "HIPAA Security Rule",
        "source": "45 CFR Part 164, Subpart C",
        "requirements": [
            ("164.308(a)(1)(ii)(B)", "Risk management", ("CRITICAL_VULNS_PATCHED", "DEVICES_MANAGED")),
            ("164.308(a)(1)(ii)(D)", "Information system activity review", ("SECURITY_MONITORING",)),
            ("164.308(a)(3)(ii)(C)", "Ending access when someone leaves", ("DORMANT_ACCOUNTS",)),
            ("164.308(a)(5)(ii)(B)", "Protection from malicious software", ("ENDPOINT_PROTECTION",)),
            ("164.308(a)(5)(ii)(D)", "Password management", ("ACCESS_KEYS_ROTATED",)),
            ("164.308(a)(6)(ii)", "Identifying and responding to incidents", ("CLOUD_THREAT_DETECTION",)),
            ("164.308(a)(7)(ii)(A)", "Data backup plan", ("BACKUP_DAILY", "BACKUP_LAST_RUN")),
            ("164.312(a)(1)", "Access control", ("REMOTE_PORTS_CLOSED", "PUBLIC_STORAGE_BLOCKED")),
            ("164.312(a)(2)(iv)", "Encryption and decryption", ("DEVICE_ENCRYPTION", "CLOUD_ENCRYPTION")),
            ("164.312(b)", "Audit controls", ("CLOUD_AUDIT_LOGGING",)),
            ("164.312(d)", "Person or entity authentication", ("EMAIL_MFA", "ADMIN_MFA", "REMOTE_ACCESS_MFA")),
        ],
    },
    {
        "id": "nist_csf_2",
        "name": "NIST Cybersecurity Framework 2.0",
        "source": "NIST CSWP 29",
        "requirements": [
            ("PR.AA-01", "Identities and credentials are managed", ("DORMANT_ACCOUNTS", "ACCESS_KEYS_ROTATED")),
            ("PR.AA-03", "Users, services and hardware are authenticated",
             ("EMAIL_MFA", "ADMIN_MFA", "REMOTE_ACCESS_MFA")),
            ("PR.AA-05", "Access permissions are managed and enforced", ("PUBLIC_STORAGE_BLOCKED",)),
            ("PR.DS-01", "Stored data is protected", ("DEVICE_ENCRYPTION", "CLOUD_ENCRYPTION")),
            ("PR.DS-11", "Backups are created, protected, maintained and tested", ("BACKUP_DAILY", "BACKUP_LAST_RUN")),
            ("PR.PS-01", "Configuration management is applied", ("DEVICES_MANAGED",)),
            ("PR.PS-02", "Software is maintained and replaced according to risk", ("CRITICAL_VULNS_PATCHED",)),
            ("PR.PS-04", "Log records are generated for monitoring", ("CLOUD_AUDIT_LOGGING",)),
            ("PR.IR-01", "Networks are protected from unauthorized access", ("REMOTE_PORTS_CLOSED",)),
            ("DE.CM-01", "Networks and network services are monitored", ("CLOUD_THREAT_DETECTION",)),
            ("DE.CM-09", "Computers, software and their data are monitored",
             ("ENDPOINT_PROTECTION", "SECURITY_MONITORING")),
        ],
    },
]


def _status(values: List[str]) -> str:
    if "no" in values:
        return ATTENTION
    if all(v == "yes" for v in values):
        return SUPPORTED
    if all(v == "not_verified" for v in values):
        return NOT_VERIFIED
    return PARTLY


def build_framework_checks(pack: Dict[str, Any]) -> Dict[str, Any]:
    """Regroup an answer pack by framework requirement. Pure."""
    answers = {a["id"]: a for a in pack["answers"]}
    frameworks = []
    for framework in FRAMEWORKS:
        counts = {SUPPORTED: 0, PARTLY: 0, ATTENTION: 0, NOT_VERIFIED: 0}
        requirements = []
        for reference, title, check_ids in framework["requirements"]:
            checks = [answers[check_id] for check_id in check_ids]
            status = _status([c["value"] for c in checks])
            counts[status] += 1
            requirements.append({
                "reference": reference,
                "title": title,
                "status": status,
                "checks": [{
                    "id": c["id"],
                    "question": c["question"],
                    "value": c["value"],
                    "value_label": c["value_label"],
                    "basis": c["basis"],
                    "evidence_source": c["evidence_source"],
                    "evidence_time": c["evidence_time"],
                    "not_checked": c["coverage"]["not_checked"],
                } for c in checks],
            })
        frameworks.append({
            "id": framework["id"],
            "name": framework["name"],
            "source": framework["source"],
            "counts": counts,
            "requirements": requirements,
        })
    return {
        "organization": pack["organization"],
        "is_demo": pack["is_demo"],
        "data_label": pack["data_label"],
        "generated_at": pack["generated_at"],
        "evidence_max_age_hours": pack["evidence_max_age_hours"],
        "disclaimer": DISCLAIMER,
        "frameworks": frameworks,
    }
