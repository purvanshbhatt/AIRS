# API contract for the Android app

For whoever builds the Android app. It covers the backend routes added on 2026-12-27 (sections 2 to 5) and the
existing routes the app needs to stop sending people to the website (section 6). Every example below was copied from
a real response of the test server.

**Status:** the new routes go to staging first. Production answers `404` for them until the next release.

## 1. Rules for every call

| Topic | Rule |
|---|---|
| Base URL | Production `https://api.resilai.org`, staging `https://airs-api-staging-227825933697.us-central1.run.app` |
| Sign-in | `Authorization: Bearer <Firebase ID token>` |
| Errors | `{"error": {"code": "...", "message": "...", "request_id": "..."}}`. Decide by HTTP status, show `message` only as a fallback. |
| `401` | Token missing or expired. Refresh it once, then ask the person to sign in. |
| `402` | The plan does not include this. Do not retry. |
| `404` | Not found, or it belongs to someone else. The API does not say which. |
| `422` | The input is wrong. Do not retry the same body. |
| Times | ISO 8601 in UTC with an offset. Show them in the phone's time zone. |
| New values | New enum values can appear. Treat an unknown one as "not verified", never as a pass, and never crash. |

What the app must not do:

- Do not show an old assessment score or ask for an assessment. The status comes from `GET /api/clinic/readiness/{org_id}`.
- While that status is `unknown`, do not show `can_recover`, and never show green.
- `can_recover` is `null` when no backup job has reported a result. Show "not verified", never yes or no. `true` means recent backups completed, not that a restore was tested.
- Do not show agent audits, or money and records "saved" figures. They are estimates, not evidence.
- Say "supports" for a framework requirement, never "compliant" or "passed".

## 2. "Is this request real?" log

The person follows fixed steps: stop, call back on a number they already had, ask for the code word, decide.
The app never judges whether a voice or message is genuine.

`POST /api/v1/request-checks/{org_id}`

```json
{
  "id": "6f1c2b1e-3a52-4d8e-9a64-0d5f1a2b3c4d",
  "channel": "phone",
  "asked_for": "money",
  "called_back": false,
  "code_word": "not_asked",
  "decision": "went_ahead",
  "checked_at": "2026-12-27T09:30:00+01:00"
}
```

| Field | Values |
|---|---|
| `id` | UUID made by the app when the person finishes the steps. Keep the same one when sending again. |
| `channel` | `phone`, `video`, `email`, `text`, `in_person`, `other` |
| `asked_for` | `money`, `password`, `records`, `other` |
| `code_word` | `matched`, `did_not_match`, `not_asked` |
| `decision` | `refused`, `went_ahead` |
| `checked_at` | When the person did it, with a time zone. More than 5 minutes in the future gives `422`. |

Answers: `201` stored; `200` this `id` was already stored, treat it as success; `409` the `id` is used elsewhere, make a new one.
Every field is required and any extra field gives `422`. There is no notes field on purpose: nobody can type a patient's name.

```json
{
  "id": "6f1c2b1e-3a52-4d8e-9a64-0d5f1a2b3c4d",
  "org_id": "test-org-123",
  "channel": "phone",
  "asked_for": "money",
  "called_back": false,
  "code_word": "not_asked",
  "decision": "went_ahead",
  "concern": "no_call_back",
  "checked_at": "2026-12-27T08:30:00+00:00",
  "recorded_at": "2026-12-27T09:45:25+00:00"
}
```

`concern` is `null`, `no_call_back` (went ahead without calling back) or `code_word_failed` (went ahead although the code
word was wrong). When it is not `null`, tell the person to call the bank or their IT person now.

Offline: save the check on the phone, show it as "waiting to send", and send it when there is a connection.

`GET /api/v1/request-checks/{org_id}` returns `{"org_id", "checks": [...], "total", "called_back", "with_concern"}`,
newest first, at most 200 checks; the three numbers count all of them. A check cannot be edited or deleted: it is dated evidence.

## 3. Live checks per framework

`GET /api/v1/questionnaires/frameworks?org_id={org_id}`

```json
{
  "is_demo": false,
  "data_label": "Live data",
  "generated_at": "2026-12-27T09:45:25.574291+00:00",
  "evidence_max_age_hours": 48,
  "disclaimer": "These checks support the requirements listed. They do not mean you are compliant. ...",
  "frameworks": [
    {
      "id": "hipaa_security_rule",
      "name": "HIPAA Security Rule",
      "source": "45 CFR Part 164, Subpart C",
      "counts": {"supported": 0, "partly_supported": 1, "needs_attention": 0, "not_verified": 10},
      "requirements": [
        {
          "reference": "164.312(d)",
          "title": "Person or entity authentication",
          "status": "partly_supported",
          "checks": [
            {
              "id": "EMAIL_MFA",
              "question": "Does every person who signs in to company email have to use a second sign-in step ...?",
              "value": "yes",
              "value_label": "Yes",
              "basis": "Microsoft 365 reports multi-factor sign-in enforced for the only switched-on account.",
              "evidence_source": "Microsoft 365",
              "evidence_time": "2026-12-27T08:45:25.550451+00:00",
              "not_checked": ["Email accounts that are not in Microsoft 365 ..."]
            }
          ]
        }
      ]
    }
  ]
}
```

- Framework ids: `hipaa_security_rule`, `nist_csf_2`.
- Requirement `status`: `supported`, `partly_supported`, `needs_attention`, `not_verified`.
- Check `value`: `yes`, `partial`, `no`, `not_verified`. `evidence_source` and `evidence_time` can be `null`.
- Always show `disclaimer` on the screen, and `evidence_source` with `evidence_time` next to each check.
- When `is_demo` is `true`, show `data_label` ("sample data") clearly.
- Do not turn `counts` into a percentage or a score.

## 4. Alerts

One hourly run on the server compares each organization with the last run and sends at most one push.

Register after sign-in, and again whenever Firebase gives a new token:

`PUT /api/v1/alerts/{org_id}/devices` with `{"token": "<FCM token>"}` returns `{"id": "<device id>", "org_id": "..."}`.
Keep `id`. Calling it again with the same token is safe. A phone gets alerts for one organization at a time: the last one registered.

Before sign-out, while the token still works: `DELETE /api/v1/alerts/{org_id}/devices/{device_id}`. Treat `404` as done.

What arrives: a title and a text that are safe on a lock screen, plus `data: {"type": "...", "org_id": "..."}`.

| `type` | Open |
|---|---|
| `critical_risk`, `action_needed` | Fixes |
| `unknown`, `safe_to_open` | Today |
| `system_silent` | Connected systems |
| `audit_soon` | Audit calendar |
| anything else | Today |

What the app needs:

- Create the notification channel `safety_alerts` (importance high) at start-up. The server sends to that channel id.
- Android 13 and later: ask for `POST_NOTIFICATIONS` after explaining why, not at first launch. If refused, everything else still works.
- Add `firebase-messaging`. It uses the same Firebase project as sign-in, and needs the sender id (project number) as well as the app id.
- Check that `org_id` is one of the person's organizations before opening a screen.

Pushes also need a scheduled job on the server that does not exist yet. Registration works without it.

## 5. AI apps in Microsoft 365

`GET /api/v1/ai-act/{org_id}/discovered`

```json
{
  "org_id": "test-org-123",
  "state": "checked",
  "message": null,
  "as_of": "2026-12-27T08:45:25.550451+00:00",
  "apps": [
    {
      "app_id": "a1",
      "name": "ChatGPT",
      "publisher": "OpenAI",
      "enabled": true,
      "permissions": ["Mail.Read"],
      "granted_for_everyone": false,
      "people_count": 2,
      "in_inventory": false
    }
  ],
  "other_app_count": 4,
  "note": "Apps are picked by name, so one with a neutral name can be missing. ..."
}
```

- `apps` means something only when `state` is `checked`. For any other state show `message`, never "no AI apps found".
  States: `checked`, `not_connected`, `no_data`, `stale`, `failed`, `not_checked`, `permission_missing`, `read_failed`.
- Say "looks like an AI app". The name was matched, nothing else.
- `in_inventory: false` offers "Add to my AI list", which opens the form in section 6 with the name filled in.
- Expect `permission_missing` for every customer for now: reading apps needs a Microsoft permission that customers have not been asked for.
- Always show `note`.

## 6. Existing routes that replace a trip to the website

| Need | Route |
|---|---|
| Create the account | Firebase Auth in the app (email and password, or Google) |
| Create the organization | `POST /api/orgs` with `{"name": "...", "industry": "...", "size": "1-50"}`. Only `name` is required. Sizes: `1-50`, `51-200`, `201-1000`, `1000+`. Returns `201` with `id`. |
| List my organizations | `GET /api/orgs` |
| Connected systems | `GET /api/v1/connectors?org_id=` |
| Connect a system | `POST /api/v1/connectors?org_id=` |
| Read a system now | `POST /api/v1/connectors/{connector_id}/sync?org_id=` |
| Remove a system | `DELETE /api/v1/connectors/{connector_id}?org_id=` |
| AI scams checklist | `GET` and `PUT /api/ai-attack-readiness/{org_id}` |
| My AI list | `GET /api/v1/ai-act/questionnaire`, `GET` and `POST /api/v1/ai-act/{org_id}/systems`, `PUT` and `DELETE .../systems/{id}` |
| Insurance answers | `GET /api/v1/questionnaires/insurance?org_id=`, and `/insurance/pdf?org_id=` for the PDF |
| Audit dates | `GET /api/governance/{org_id}/audit-calendar` |

Connecting a system: the fields for each type are in `frontend/src/pages/Connectors.tsx` (the form definitions, and the
`credentials` object built when saving). Microsoft 365 is `connector_type: "microsoft"`, `auth_method: "oauth"`,
`credentials: {"tenant_id", "client_id", "client_secret"}`. The API never returns credentials. Do not store them on the
phone, log them, or keep them on screen after saving. Turn off screenshots on that screen.

On the free plan, connecting and reading a system answer `402`. Whether the first system becomes free is not decided:
show what the plan includes and do not promise it.
