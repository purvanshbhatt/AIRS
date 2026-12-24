"""
AI attack readiness check.

A short yes/no checklist of the controls that stop the AI-enabled attacks
small businesses and clinics actually meet: cloned-voice and deepfake payment
fraud, AI-written phishing, assistants and agents tricked by prompt injection,
and poisoned AI add-ons.

Each control cites the real incident or official warning behind it. The
result is deterministic: an answer of "yes" means the control is in place,
"no" is a gap, "unsure" or no answer counts as not answered, and "na" (only
where a control allows it) leaves the control out. No LLM decides anything
here, and this check does not change the 0-100 readiness score.

Framework references are fixed, human-reviewed mappings at the category level
(NIST CSF 2.0 categories, HIPAA Security Rule sections).
"""

from __future__ import annotations

from typing import Dict, List, Optional

CATALOG_VERSION = "2026-12-23"

ANSWER_VALUES = ("yes", "no", "unsure", "na")

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2}

FBI_IMPERSONATION_PSA = {
    "label": "FBI alert I-051525-PSA (May 2025): AI voice messages impersonating senior officials",
    "url": "https://www.fbi.gov/investigate/cyber/alerts/2025/senior-us-officials-impersonated-in-malicious-messaging-campaign",
}

CONTROLS: List[Dict] = [
    {
        "id": "ai_payment_callback",
        "title": "Call back before money moves",
        "question": (
            "Before anyone pays a new bank account, or changes payroll or supplier bank details, "
            "do they call the person back on a number you already had (never one from the email, text or call)?"
        ),
        "why": (
            "Cloned voices and deepfake video calls are now used to order payments. In 2024 a finance worker in "
            "Hong Kong paid out about US$25 million after a video call in which every other 'colleague' was a deepfake. "
            "The FBI advises checking any such request on a number you find yourself."
        ),
        "fix": [
            "Write a one-line rule: no new payee or bank-detail change without a call-back to a known number.",
            "Keep the known numbers in a list that is not in email.",
            "Tell your bank and payroll provider you want the same check on their side.",
        ],
        "severity": "critical",
        "applies_to": "all",
        "allows_na": False,
        "source": FBI_IMPERSONATION_PSA,
        "frameworks": {"nist_csf": ["PR.AA", "PR.AT"], "hipaa": []},
    },
    {
        "id": "ai_code_word",
        "title": "A code word for urgent requests",
        "question": (
            "Do owners, managers and the people who handle money share a code word or question to confirm "
            "urgent requests made by phone, voice note or video?"
        ),
        "why": (
            "A few seconds of someone's voice from a video or voicemail is enough to clone it. "
            "The FBI recommends a secret word or phrase to confirm who you are talking to."
        ),
        "fix": [
            "Agree a code word in person, not by email or chat.",
            "Change it when someone who knew it leaves.",
        ],
        "severity": "high",
        "applies_to": "all",
        "allows_na": False,
        "source": FBI_IMPERSONATION_PSA,
        "frameworks": {"nist_csf": ["PR.AT"], "hipaa": ["164.308(a)(5)"]},
    },
    {
        "id": "ai_phishing_resistant_mfa",
        "title": "Phishing-proof sign-in for key accounts",
        "question": (
            "Do email, banking, payroll and admin accounts use phishing-resistant sign-in "
            "(passkeys, security keys, or an authenticator app with number matching) instead of text-message codes?"
        ),
        "why": (
            "In a 2024 study, fully AI-written spear-phishing emails got 54% of people to click, "
            "against 12% for ordinary phishing. Well-written lures will get through, so the sign-in itself has to resist them."
        ),
        "fix": [
            "Turn on passkeys or number matching in Microsoft 365 or Google Workspace for everyone.",
            "Start with whoever can pay money, reset passwords or see patient records.",
        ],
        "severity": "high",
        "applies_to": "all",
        "allows_na": False,
        "source": {
            "label": "Heiding et al., 'Evaluating LLMs' capability to launch fully automated spear phishing campaigns' (ICML 2025)",
            "url": "https://arxiv.org/abs/2412.00586",
        },
        "frameworks": {"nist_csf": ["PR.AA"], "hipaa": ["164.312(d)"]},
    },
    {
        "id": "ai_assistant_access",
        "title": "AI assistants only see what they should",
        "question": (
            "If you use an AI assistant that can read work email or files (Microsoft 365 Copilot, Gemini in "
            "Workspace, ChatGPT connectors), have you checked that files and mailboxes are only shared with the people who need them?"
        ),
        "why": (
            "An assistant can read everything its user can, including files shared with 'everyone'. "
            "With EchoLeak (CVE-2025-32711, fixed June 2025) one crafted email, never opened, could make "
            "Microsoft 365 Copilot send out data it could reach."
        ),
        "fix": [
            "Remove 'anyone with the link' and 'everyone' sharing from folders with patient, payroll or customer data.",
            "Give the assistant only to the people who need it at first.",
        ],
        "severity": "high",
        "applies_to": "all",
        "allows_na": True,
        "source": {
            "label": "Microsoft security advisory CVE-2025-32711 (EchoLeak)",
            "url": "https://msrc.microsoft.com/update-guide/vulnerability/CVE-2025-32711",
        },
        "frameworks": {"nist_csf": ["PR.AA", "PR.DS"], "hipaa": ["164.308(a)(4)", "164.312(a)(1)"]},
    },
    {
        "id": "ai_agent_approval",
        "title": "A person approves what AI agents do",
        "question": (
            "Do AI agents and automations need a person's approval before they send email, move money, "
            "change records or delete data?"
        ),
        "why": (
            "Instructions hidden in a web page, email or tool description can steer an AI agent. In November 2025 "
            "Anthropic reported an espionage campaign in which AI agents carried out most of the intrusion work themselves."
        ),
        "fix": [
            "Switch on approval steps for any agent action that sends, pays, changes or deletes.",
            "Do not give one agent your email, your payments and the open web at the same time.",
            "Use a separate account for each agent with only the access it needs.",
        ],
        "severity": "high",
        "applies_to": "all",
        "allows_na": True,
        "source": {
            "label": "Anthropic: Disrupting the first reported AI-orchestrated cyber espionage campaign (Nov 2025)",
            "url": "https://www.anthropic.com/news/disrupting-AI-espionage",
        },
        "frameworks": {"nist_csf": ["PR.AA", "PR.PS"], "hipaa": ["164.308(a)(4)"]},
    },
    {
        "id": "ai_addons_approved",
        "title": "Only approved AI add-ons",
        "question": (
            "Are only approved AI add-ons installed (browser extensions, AI plug-ins, MCP servers, agent 'skills'), "
            "with someone told before a new one is added?"
        ),
        "why": (
            "AI add-on marketplaces are now a malware channel: the ClawHavoc campaign planted 1,184 malicious "
            "agent skills in one marketplace, with the payloads hosted on Hugging Face."
        ),
        "fix": [
            "Keep a short list of allowed AI add-ons and remove the rest.",
            "Block installing browser extensions without approval in your device management.",
        ],
        "severity": "medium",
        "applies_to": "all",
        "allows_na": False,
        "source": {
            "label": "Cloud Security Alliance research note: AI hub supply chain weaponization",
            "url": "https://labs.cloudsecurityalliance.org/research/csa-research-note-huggingface-clawhub-malware-supply-chain-2/",
        },
        "frameworks": {"nist_csf": ["GV.SC", "ID.AM"], "hipaa": ["164.308(a)(1)(ii)(B)"]},
    },
    {
        "id": "ai_cli_guardrails",
        "title": "AI coding tools keep their safety prompts",
        "question": (
            "On work computers, are AI coding or command-line assistants never run with their permission prompts "
            "switched off, and are passwords and keys kept out of plain files?"
        ),
        "why": (
            "In August 2025 a poisoned version of the Nx package told the AI command-line tools already installed "
            "on developers' machines to search for secrets; over a thousand valid GitHub tokens leaked."
        ),
        "fix": [
            "Do not use 'skip permissions' or 'yolo' modes on machines with company access.",
            "Move keys and passwords into a password manager or secrets store.",
        ],
        "severity": "medium",
        "applies_to": "all",
        "allows_na": True,
        "source": {
            "label": "Wiz Research: s1ngularity supply chain attack (Aug 2025)",
            "url": "https://www.wiz.io/blog/s1ngularity-supply-chain-attack",
        },
        "frameworks": {"nist_csf": ["PR.PS", "PR.DS"], "hipaa": ["164.308(a)(1)(ii)(B)"]},
    },
    {
        "id": "ai_phi_baa",
        "title": "Patient data only goes to AI tools with a BAA",
        "question": (
            "Does every AI tool that sees patient information (AI scribe, chatbot, transcription) have a signed "
            "Business Associate Agreement, and are staff told never to paste patient details into free chatbots?"
        ),
        "why": (
            "Free consumer chatbots do not sign Business Associate Agreements. Patient details pasted into one go "
            "to a company with no legal duty to protect them."
        ),
        "fix": [
            "List every AI tool staff use, including ones adopted quietly, and check each for a signed BAA.",
            "Block or replace the tools that have none, and tell staff which ones are allowed.",
            "Add the AI tools to your HIPAA risk analysis.",
        ],
        "severity": "critical",
        "applies_to": "phi",
        "allows_na": False,
        "source": {
            "label": "45 CFR Part 164 (HIPAA Security and Privacy Rules)",
            "url": "https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-C/part-164",
        },
        "frameworks": {"nist_csf": ["GV.SC"], "hipaa": ["164.308(b)(1)", "164.502(e)", "164.308(a)(1)(ii)(A)"]},
    },
    {
        "id": "ai_scam_training",
        "title": "Staff have practised spotting AI scams",
        "question": (
            "In the last 12 months, has everyone who can approve payments or reset passwords practised spotting "
            "an AI voice, video or email scam?"
        ),
        "why": (
            "AI-written lures no longer carry the typos people were taught to look for. What still works is a habit: "
            "stop, and check the request another way."
        ),
        "fix": [
            "Run a 20-minute session using a real example, such as the US$25 million deepfake video call.",
            "Practise the call-back rule out loud, so it feels normal to use.",
        ],
        "severity": "medium",
        "applies_to": "all",
        "allows_na": False,
        "source": FBI_IMPERSONATION_PSA,
        "frameworks": {"nist_csf": ["PR.AT"], "hipaa": ["164.308(a)(5)"]},
    },
]

CONTROLS_BY_ID = {c["id"]: c for c in CONTROLS}
_POSITION = {c["id"]: i for i, c in enumerate(CONTROLS)}


def controls_for(handles_patient_data: bool) -> List[Dict]:
    """The controls that apply: the patient-data control only for orgs that handle PHI."""
    return [c for c in CONTROLS if c["applies_to"] == "all" or handles_patient_data]


def normalise_answer(control_id: str, value: Optional[str]) -> Optional[str]:
    """A valid answer to this control, or None."""
    control = CONTROLS_BY_ID.get(control_id)
    if control is None or value is None:
        return None
    value = str(value).strip().lower()
    if value not in ANSWER_VALUES:
        return None
    if value == "na" and not control["allows_na"]:
        return None
    return value


def evaluate(answers: Dict[str, str], handles_patient_data: bool) -> Dict:
    """
    Deterministic result: which controls are in place, which are gaps and
    which still need an answer. Gaps come most severe first.
    """
    items = []
    for control in controls_for(handles_patient_data):
        answer = normalise_answer(control["id"], answers.get(control["id"]))
        status = {"yes": "in_place", "no": "gap", "na": "not_applicable"}.get(answer or "", "not_answered")
        items.append({**control, "answer": answer, "status": status})

    counted = [i for i in items if i["status"] != "not_applicable"]
    gaps = sorted(
        (i for i in items if i["status"] == "gap"),
        key=lambda i: (SEVERITY_ORDER[i["severity"]], _POSITION[i["id"]]),
    )
    return {
        "catalog_version": CATALOG_VERSION,
        "handles_patient_data": handles_patient_data,
        "controls": items,
        "summary": {
            "applicable": len(counted),
            "in_place": sum(1 for i in counted if i["status"] == "in_place"),
            "gaps": len(gaps),
            "critical_gaps": sum(1 for g in gaps if g["severity"] == "critical"),
            "not_answered": sum(1 for i in counted if i["status"] == "not_answered"),
        },
        "top_gaps": [g["id"] for g in gaps],
    }
