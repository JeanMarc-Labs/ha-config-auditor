# 🛡️ H.A.C.A — Home Assistant Config Auditor

<div align="center">

![Version](https://img.shields.io/badge/version-1.9.1-orange)
![HA](https://img.shields.io/badge/Home%20Assistant-2024.1+-blue)
![Tests](https://img.shields.io/badge/tests-2172%20passed-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)
![HACS](https://img.shields.io/badge/HACS-Custom-blue)

**Audit, detect and automatically fix issues in your Home Assistant configuration.**

[Full Documentation](https://jeanmarc-labs.github.io/docs-haca/documentation.html) · [README Français](README.fr.md) · [Report a bug](https://github.com/JeanMarc-Labs/ha-config-auditor/issues)

</div>

---

## Why H.A.C.A?

Over time, a Home Assistant setup accumulates stale automations, ghost entities, broken references, silently draining batteries and hard-to-spot performance issues. H.A.C.A does this work for you — automatically, continuously, from a dedicated sidebar panel.

---

## Features

| Feature | Description |
|---|---|
| 🔍 **Continuous audit** | Auto-scan every 60 min (configurable). Real-time 0-100 health score exposed as HA sensor. |
| ⚡ **1-click fixes** | Before/after preview. Direct application with automatic YAML backup. |
| 🤖 **Built-in AI** | Explanations, description suggestions, complex automation optimization and conversational assistant via your HA-configured LLM. Native LLM API — no prompt hacks. |
| 📊 **History & Trends** | Health score tracking over time. Diff comparison between scans. PDF, Markdown and JSON reports. Configurable frequency (daily / weekly / monthly). |
| 🔋 **Batteries + Predictions** | Monitor all devices. Linear regression lifetime predictions. 7-day advance alerts. CSV export. |
| 🗄️ **Recorder DB + Impact** | Detect and purge orphan entities. Estimated impact of each automation (writes/day, MB/year). Copy-paste YAML exclude block. |
| 🔒 **Security** | Detection of hardcoded secrets, sensitive data and vulnerable configurations. Admin-only destructive operations. |
| ✅ **Compliance** | Audit naming conventions, missing icons, missing areas, unused labels — configurable per check type. |
| 🗺️ **Area Complexity** | Interactive complexity heatmap per area. Merge and split suggestions. |
| 🔄 **Redundancies** | Detect automations with identical triggers, blueprint candidates, and automations replaceable by native HA features. |
| 🧩 **Helpers** | Dedicated tab for all `input_*` and timers with unused-helper detection. |
| 🔗 **MCP Server (61 tools)** | Built-in Model Context Protocol server for 12 AI agents: Claude Desktop, Cursor, VS Code, Windsurf, Cline, n8n and more. |
| 🩺 **X-ray** | The house area by area, with its issues on it. For any object: what uses it, and what breaks without it. |
| 🔁 **Device replacement** | A new device takes the place of an old one: names, automations, dashboards and history. Preview first, undo afterwards. |
| 🗂️ **Dependency graph** | Animated graph of what is linked to what. Works without the Internet, a click opens the sheet of the object, CSV and Markdown exports. |

---

## Installation

### Via the Marketplace (recommended, Home Assistant 2026.11 or newer)

> The Marketplace tells you when an update is available.

1. **Settings → Marketplace** → **Add from link** (Home Assistant asks you to connect a GitHub account the first time)
2. GitHub link: `https://github.com/JeanMarc-Labs/ha-config-auditor` → **Add**
3. Open **H.A.C.A** in the list → **Install**
4. **Restart Home Assistant** (full restart required)
5. **Settings → Devices & Services → + Add Integration** → search **H.A.C.A**

### Via HACS (before Home Assistant 2026.11)

The Marketplace replaced HACS in Home Assistant 2026.11. On an older version:

1. In HACS → **⋮** → **Custom repositories**
2. URL: `https://github.com/JeanMarc-Labs/ha-config-auditor` · Category: **Integration**
3. Search **H.A.C.A** → **Download**, then steps 4 and 5 above

> ✅ The H.A.C.A panel appears in your sidebar. All configuration is done from this panel.

### Manual installation

```bash
git clone https://github.com/JeanMarc-Labs/ha-config-auditor.git
cp -r ha-config-auditor/custom_components/config_auditor /config/custom_components/
# Restart HA, then add the integration via Settings → Devices & Services
```

### Requirements

- Home Assistant **2024.1** or newer
- Python 3.12+ (bundled with HA)
- Read/write access to `/config/`

---

## Navigation

The H.A.C.A panel is organized into **12 main tabs**:

| Tab | Content |
|---|---|
| **Issues** | All detected issues — 12 sub-tabs: All · Security · Automations · Scripts · Scenes · Entities · Helpers · Performance · Blueprints · Dashboards · **Area Map** · **Redundancies** |
| **Recorder** | SQLite orphans · **Impact** (writes/day, MB/year) |
| **History** | Scan history, score chart, diff between versions |
| **Backups** | YAML backups created before each fix · **Replaced devices**, to undo a replacement |
| **Reports** | PDF/Markdown/JSON reports |
| **X-ray** | The house floor by floor and area by area — see [X-ray](#x-ray) |
| **Dep. Graph** | Dependency graph, with the sheet of each object and exports of the relations |
| **Batteries** | Monitor · **Predictions** (linear regression) |
| **Chat** | AI conversational assistant, with the read tools of H.A.C.A |
| **Compliance** | Metadata quality audit |
| **Integrations** | Integrations, cards and themes, with their version, their updates and those nothing uses |
| **Config** | What H.A.C.A ignores, options, thresholds, MCP server, report frequency, enabled issue types |

---

## Health Score

The score, from 0 to 100, measures what works in your configuration. Each issue costs points according to its severity and its category, relative to the size of your installation. The more issues a category already has, the less each new one costs, up to a maximum per category: solving one always brings something back.

| Issue | Effect on the score |
|---|---|
| A serious security issue, such as a secret in plain text | Puts the score out of 74 instead of 100 |
| A missing entity still in use | Puts the score out of 84 instead of 100 |
| Missing names and descriptions, the whole Compliance tab | None: listed, but free |
| An issue you [ignore](#exclusions) | None |

To raise it:

- **Where to start**, under the score, names the five objects (an automation, an entity…) that bring the most points once solved. A click shows only their issues.
- **Issues → All → By object** gathers the issues of each object on one line, the most rewarding first.
- **History** names the issues that appeared or were solved between two scans, with the points each took or gave back.

`sensor.h_a_c_a_health_score` is *unknown* after a start, until the first scan. Its `score_model` attribute tells which calculation gave the score (`4` since 1.9.0): do not compare scores from two different models.

---

## X-ray

The **X-ray** tab shows the house floor by floor and area by area, one pill per device, with its issues, what is unavailable in it and a low battery. The devices without an area are gathered at the bottom, apart from the services (weather, online accounts…), which need none.

- **Filters** — all, those with issues, those with a battery (with its level), those without an area. Press `/` to search.
- **House / List** — the same house drawn, or as a tree that can be used with the keyboard alone.
- **A click opens the sheet** of a device or an area. The **X-ray** button of an issue opens the sheet of its automation or entity.

The sheet lists the issues of the object, with their usual buttons, and answers three questions:

| Section | What it says |
|---|---|
| **Used by** / **Uses** | The automations, scripts, scenes, groups, blueprints and dashboards linked to the object, and what it relies on itself. *Probable* marks a link read in a template |
| **What breaks without it** | What names the object, or one of its entities: the reference would point to nothing |
| **What works on without it** | What reaches it through an area, a floor, a label or a group, and goes on with the rest |

The links are those of the last scan, read in Home Assistant only: H.A.C.A does not see what Node-RED or AppDaemon uses. Check there too before you delete something.

The **Dep. Graph** tab draws the same objects as an animated graph, without needing the Internet, and a click opens the same sheet. It only draws the links written by name; those that go through an area, a floor, a label, a template or a dashboard are in the sheet. The relations can be exported as CSV or Markdown, for the whole graph from its bar, for one object from its sheet.

---

## Replacing a Device

When a device breaks down, or gives way to another model, H.A.C.A gives its place to the new one: automations, dashboards, helpers and history carry on.

Add the new device to Home Assistant first, and **do not delete the old one**. Then, in the **X-ray** tab, open the sheet of the old device and press **Replace this device**:

1. **Choose the new device.** Only those that do the same thing are offered, the newest and the unused ones first.
2. **Check the pairs**: which new entity takes the place of which old one.
3. **Read the preview**: every change, file by file and dashboard by dashboard, and what is left for you to do by hand. Nothing is written yet.
4. **Apply.**

What it does:

- Each new entity takes the `entity_id` of the old one and continues its history. The old one gets an `entity_id` ending in `_old`.
- The new device takes the name, the area and the labels of the old one, except for what you have already given it.
- In automations, the blocks that name the device itself are rewritten to name the entity when there is one, so that the next replacement leaves them alone.
- The automations started by these entities are turned off for the moment of the exchange, then on again.
- It is all or nothing: if Home Assistant would reject a single change, nothing is written.

**To undo it**: **Backups** tab → *Replaced devices*. The last ten replacements are there. Undoing one is refused once the old device has been deleted, or once a file or a dashboard it changed has been edited since: keep the old device until you have checked that everything works.

The same thing exists as [actions](#ha-actions), and the `haca_replace_device` MCP tool gives AI agents the preview only.

---

## Configuration

> ⚠️ **All configuration is done from the H.A.C.A panel** (⚙️ Config tab), not from Settings → Devices & Services.

| Option | Default | Description |
|---|---|---|
| `scan_interval` | 60 min | Auto-scan interval (5–1440 min) |
| `startup_scan_enabled` | true | Full scan when Home Assistant starts |
| `event_monitoring_enabled` | true | New scan after an automation, a script or a scene changes |
| `battery_critical` / `battery_low` / `battery_warning` | 5 / 15 / 25 % | Battery thresholds: high, medium and low severity |
| `battery_notifications_enabled` | true | Notification when a battery is low |
| `notify_high_severity` | true | Notification for new HIGH issues (`notify_medium_severity` and `notify_low_severity`: off) |
| `repairs_enabled` | true | Sends the HIGH issues to Settings → Repairs |
| `history_retention_days` | 365 | How long the scan history is kept |
| `report_frequency` | weekly | Automatic report frequency: `daily` / `weekly` / `monthly` / `never` |
| `ignore_off_automations` | false | Skips automations that are turned off — except one another automation, a script or a scene names, which may turn it back on |
| `mcp_server_enabled` | **off** | MCP server over HTTP — see [Security & privacy](#security--privacy) |
| `llm_api_enabled` | **off** | Offers the H.A.C.A tools to HA conversation agents |
| `llm_write_enabled` | false | Lets those agents use the write tools (administrators only) |
| `proactive_agent_enabled` | **off** | Autonomous analysis and periodic AI report |

---

## Exclusions

What you leave out counts nowhere: not in the score, the sensors, Repairs, the notifications or the MCP tools. **Configuration → What HACA ignores** lists all of it on one page, and each line leads to where it is changed.

### Ignoring one issue

The **Ignore** button on an issue leaves out that one only: for good, for 7 or 30 days, or until a date, with a reason if you want to remember why. It applies at once. The issue stays ignored if its automation is renamed, and comes back with the first scan after the end date.

Ignored issues are folded at the bottom of their list, each with a **Stop ignoring** button.

### Ignoring entities, areas and floors

Three ways, and they add up. They apply at the next scan:

- **The `haca_ignore` label** — add it to any entity, device or area to exclude it from all scans. On an area, it covers the area's devices and entities; an entity placed in another area than its device follows its own.
- **Floors** — Home Assistant has no labels on floors, so tick them under *Configuration → Ignore a floor*. Every area of the floor is covered, including those added later.
- **Glob patterns** — *Configuration → Ignore entities with a pattern*, one [glob](https://docs.python.org/3/library/fnmatch.html) per line (`sensor.bbq_*`, `climate.garage?`). Any entity whose `entity_id` matches is skipped by every scan, exactly as if it carried the label.

The automations, scripts and scenes filed in an excluded area or floor **stay audited**: one filed under *Garage* may well run the whole house. Put the label on the automation itself to exclude it.

The label can only be put on something Home Assistant knows about. A card pointing at an entity you deleted, or a device you power down on purpose whose integration therefore never starts, has no registry entry at all — there is nothing to label. A pattern is tested on the `entity_id` itself, so it covers those too. On a *missing*, *unavailable* or *zombie entity* issue, the **Ignore** button offers **Ignore entity**, which adds that entity_id to the list for you.

### Ignoring one check on one entity

To keep an entity in the audit but turn one check off for it, give it a label whose ID is `haca_ignore_` followed by the issue type — the type in the issue's ID, in lower case. Every other check keeps running on it.

A storm or leak alert meant to stay quiet for months: `HACA-AUTO-NEVER_TRIGGERED-8c1a6908` → label `haca_ignore_never_triggered`. Add `haca_ignore_ghost_automation` as well for when, having run once, it stays quiet for 90 days.

Home Assistant derives a label's ID from the name it is created with, so a label named *HACA ignore never triggered* works too; renaming it afterwards does not change its ID. A label on a device covers all its entities; on an area, everything filed there, automations, scripts and scenes included. The issues it removes count neither in the score nor in Repairs. To turn a check off everywhere, use *Configuration → Issue types to detect* instead.

---

## Artificial Intelligence

### Native HA LLM API

HACA registers itself as a **native LLM API** in Home Assistant. Turn it on under **Configuration → Exposed features** (it is off on a new install), then choose it once:

> Settings → Voice Assistants → [your agent] → LLM API → **HACA**

After that, Mistral, Gemini, Llama or any HA conversation agent can use the HACA tools natively. If the preferred agent fails (quota, timeout), the next available agent is tried automatically.

**Read-only by default.** Attaching the HACA API to an agent gives it to everything that talks to that agent — an Assist satellite, a smart speaker, an Alexa or Google integration. So the agent only gets the read tools (diagnose, explain, suggest). The tools that write — configuration files, service calls such as `lock.unlock` — are added only when **both** of these hold:

- **Configuration → AI agents → Allow write tools** is enabled (off by default), and
- the person the conversation belongs to is a Home Assistant administrator.

A voice satellite with no authenticated user is never an administrator. When write tools are withheld, the agent simply does not have them and says so, rather than failing mid-operation.

### AI Chat

The **Chat** tab answers your questions about your configuration. The AI looks up what it needs with the read tools of H.A.C.A (automations, entities, history, dashboards, traces…), explains, and writes the YAML for you to copy.

Example requests:
```
"Which automations turn on the living room light, and when?"
"Analyze the 5 automations with the highest Recorder impact and write the exclusion YAML block"
"Why did the night_lights automation not run yesterday?"
```

The Chat does not change anything itself. To let an AI write, use [Assist with the write tools allowed](#native-ha-llm-api), or an external agent through the [MCP server](#mcp-server-61-tools).

### AI buttons on issues

Each issue has an **AI** button:

- **A missing name or description** (`no_alias`, `no_description`): the AI suggests one, you edit it if you like, then apply it.
- **Any other issue**: the **Chat** opens with a request already written for that issue. The AI explains the problem and proposes the fix.

### MCP Server (61 tools)

The built-in MCP server exposes all H.A.C.A and HA tools to external AI agents:

```
# Server URL
http://homeassistant.local:8123/api/haca_mcp

# Authentication header
Authorization: Bearer <long-lived token of a Home Assistant administrator>
```

**Tool categories:** Audit HACA · Discovery · Control · Automations & Scripts · Blueprints · Scenes · Dashboards · Monitoring · Helpers & Areas · Config files · Security & Validation

**The MCP endpoint requires an administrator token.** The tools write configuration files and can call any service, which Home Assistant reserves for admins; a long-lived token issued by a non-admin account gets `403`. Every service call made through MCP is attributed to the token's owner in the Home Assistant logbook. `/api/haca_mcp/info` is admin-only too.

Supported agents: Claude Code · Claude Desktop · Cursor · VS Code/Copilot · Windsurf · Cline · Antigravity · Continue.dev · Open WebUI · n8n · HTTP/REST · Gemini CLI

---

## Security & privacy

H.A.C.A reads your entire configuration, can rewrite it, and can hand parts of it to an AI. This section states exactly what that opens, what leaves your machine, and how to close each of it.

### What H.A.C.A exposes

| Surface | Who can reach it | New install |
|---|---|---|
| H.A.C.A sidebar panel | Administrators only | on |
| 43 `haca/*` WebSocket commands (everything the panel calls) | Administrators only | on |
| 28 `config_auditor.*` HA actions | Administrators only | on |
| `/api/config_auditor/report/<file>` — generated reports | Authenticated administrators | on |
| `/api/haca_mcp` — MCP server, 61 tools over HTTP | Administrator token; anything else gets `403` | **off** |
| `/api/haca_mcp/info` — MCP discovery document | Administrator token | **off** |
| H.A.C.A LLM API — the same 61 tools offered to HA conversation agents | Read tools: anyone who talks to that agent. Write tools: administrators, and only with `llm_write_enabled` on | **off** |
| Proactive agent — periodic report, AI-enriched | Runs on its own; calls the AI provider configured in HA | **off** |

Two things are worth knowing about that table:

- **The last three are off on a new installation.** They are the only features that reach outside the panel, so you turn them on knowing what they open — from Configuration → **Exposed features**. An entry created *before* v1.8.0 was migrated with all three **on**, so nothing broke on upgrade; if you never used them, turn them off.
- **Reports are not static files.** They used to be served from a plain static path, which Home Assistant serves without authentication, under predictable names. They now go through an authenticated admin-only view.

### What is sent to an LLM, and when

H.A.C.A never contacts an AI provider itself. It calls whatever you have configured in Home Assistant — an `ai_task` entity, or a conversation agent — so the provider, the account and the billing are the ones you already set up there.

| When | What leaves your instance |
|---|---|
| You press the **AI** button on an issue | The issue's type, severity, message, recommendation, and the entity ID or alias |
| You type in the **Chat** tab | Your message, plus whatever the tools you let it call return |
| You open a **fix suggestion** modal | The field being fixed and the surrounding automation |
| You run the **automation optimizer** or ask for a description | The automation's YAML |
| **Proactive agent**, on its own | Health score, issue counts by severity, and the top 5 issues — entity ID plus the first 100 characters of each message |

Only the last row happens without you asking. It is off on a new install, and `report_frequency: never` stops it on an existing one.

**The fallback chain is worth understanding.** A single AI call tries *every* `ai_task` entity, then *every* conversation agent — your preferred Assist pipeline first, the rest in discovery order — until one answers. So if your local agent is down or out of quota, the same prompt goes to the next provider you have configured, which may be a cloud one. There is no per-call provider pin. If that matters to you, keep a single AI provider configured in Home Assistant, or leave the proactive agent off.

### Turning it all off

Everything above is a toggle in the panel's **Configuration** tab:

| Option | Effect when off |
|---|---|
| `mcp_server_enabled` | The `/api/haca_mcp` endpoints are not registered at all |
| `llm_api_enabled` | The HACA LLM API disappears from Settings → Voice assistants |
| `llm_write_enabled` | Conversation agents keep the read tools and lose the 31 write ones |
| `proactive_agent_enabled` | No autonomous analysis, no AI report |
| `report_frequency: never` | Keeps the agent's event monitoring, drops the periodic report |

Changing one of the first three reloads the integration, so the change takes effect immediately. Removing the integration removes every endpoint and service with it; `.haca_backups/` and `haca_reports/` stay on disk for you to delete.

### Do not expose Home Assistant directly on the internet

Every H.A.C.A endpoint requires an administrator, but an administrator is proven by a bearer token — and a long-lived token that leaks gives its holder your configuration files, `lock.unlock`, and `alarm_control_panel.disarm` through a single HTTP endpoint. That is true of Home Assistant with or without H.A.C.A; H.A.C.A raises what is reachable through one URL.

Reach your instance through Home Assistant Cloud, a VPN, or a reverse proxy with MFA in front of it. Do not port-forward 8123. Issue MCP tokens from an account you can revoke, and revoke them in Settings → Security when an agent no longer needs one.

---

## Detected Issue Types

The main checks, among the 90. The full list, with what each one means, is in the [documentation](https://jeanmarc-labs.github.io/docs-haca/documentation.html#ref-issues). Each can be turned off under *Configuration → Issue types to detect*; the 14 that are only a matter of taste (missing descriptions, unused helpers…) are off on a new install.

### 🤖 Automations & Scripts

| Type | Severity | Fix |
|---|---|---|
| `device_id_in_trigger` / `device_id_in_condition` / `device_id_in_action` / `device_id_in_target` | 🔴 HIGH | ✅ 1 click |
| `device_trigger_platform` / `device_condition_platform` | 🔴 HIGH | ✅ 1 click |
| `template_simple_state` / `incorrect_mode_motion_single` | 🔴 HIGH | ✅ 1 click |
| `unknown_service` / `duplicate_automation` / `script_cycle` / `empty_script` | 🔴 HIGH | By hand or with the AI |
| `unknown_area_reference` / `unknown_floor_reference` / `unknown_label_reference` | 🔴 HIGH | By hand or with the AI |
| `probable_duplicate_automation` / `excessive_delay` / `god_automation` | 🟡 MEDIUM | By hand or with the AI |
| `no_alias` | 🟡 MEDIUM | ✅ AI suggestion |
| `no_description` | 🔵 LOW | ✅ AI suggestion |
| `deprecated_service` / `never_triggered` / `complex_automation` | 🔵 LOW | By hand or with the AI |

### 📦 Entities, Helpers & Dashboards

| Type | Severity | Fix |
|---|---|---|
| `zombie_entity` / `broken_device_reference` | 🔴 HIGH | ✅ 1 click |
| `disabled_but_referenced` / `dashboard_missing_entity` / `blueprint_file_not_found` | 🔴 HIGH | By hand or with the AI |
| `unavailable_entity` | 🔴 HIGH if used, else 🟡 MEDIUM | By hand or with the AI |
| `ghost_registry_entry` | 🟡 MEDIUM | ✅ 1 click |
| `stale_entity` | 🟡 MEDIUM if used, else 🔵 LOW | By hand or with the AI |
| `group_missing_entities` / `unknown_state` | 🟡 MEDIUM | By hand or with the AI |

### ⚡ Performance

| Type | Severity | Fix |
|---|---|---|
| `expensive_template_states_all` / `expensive_template_selectattr` | 🔴 HIGH | By hand or with the AI |
| `potential_self_loop` / `high_parallel_max` / `high_complexity_actions` | 🟡 MEDIUM | By hand or with the AI |
| `noisy_entity` | 🟡 MEDIUM / 🔵 LOW | By hand or with the AI |

### 🛡️ Security

| Type | Severity | Fix |
|---|---|---|
| `hardcoded_secret` / `sensitive_data_exposure` | 🔴 HIGH | By hand or with the AI |

### ✅ Compliance

| Type | Severity | Fix |
|---|---|---|
| `compliance_yaml_file_not_loaded` / `compliance_automation_no_unique_id` | 🟡 MEDIUM | By hand or with the AI |
| `compliance_no_friendly_name` / `compliance_entity_no_area` / `compliance_unused_label` / `compliance_area_no_icon` / … | 🔵 LOW | By hand or with the AI |

The **Area Map** and **Redundancies** sub-tabs are analyses, not issues: they suggest what could be merged, split or replaced by a native feature, and weigh nothing in the score.

---

## HA Actions

```yaml
# Full audit
action: config_auditor.scan_all

# Selective scans
action: config_auditor.scan_automations
action: config_auditor.scan_entities

# Preview a fix
action: config_auditor.preview_device_id
data:
  automation_id: "abc123"

# Apply a fix (with automatic backup)
action: config_auditor.fix_device_id
data:
  automation_id: "abc123"
  dry_run: false  # true = simulate without writing

# Generate a report, in PDF, Markdown and JSON
action: config_auditor.generate_report

# Replace a device: simulated unless dry_run is false
action: config_auditor.replace_device
data:
  old_device: "<device id>"
  new_device: "<device id>"
  dry_run: false
response_variable: replacement

# Undo it, with the replacement_id the action above returned
action: config_auditor.undo_replace_device
data:
  replacement_id: "20261231_101500"
response_variable: undone
```

---

## Dashboard Integration

```yaml
automation:
  - alias: "HACA: Low health score alert"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.h_a_c_a_health_score
        below: 70
    actions:
      - action: notify.mobile_app
        data:
          title: "⚠️ HA config degraded"
          message: "Score: {{ states('sensor.h_a_c_a_health_score') }}/100"
```

**Available sensors:**

| Sensor | Description |
|---|---|
| `sensor.h_a_c_a_health_score` | Health score (0–100) |
| `sensor.h_a_c_a_total_issues` | Total number of issues |
| `sensor.h_a_c_a_<category>_issues` | Issues of one category: `automation`, `script`, `scene`, `blueprint`, `entity`, `helper`, `dashboard`, `performance`, `security`, `compliance` |
| `sensor.h_a_c_a_battery_alerts` | Batteries under a threshold. Attributes: `alert_7d`, `battery_count`, `alert_entities` |
| `sensor.h_a_c_a_recorder_orphans` | Entities left in the database. Attribute: `wasted_mb` |

An installation that dates from an old version may have kept other names: **Settings → Devices & Services → H.A.C.A** lists yours.

Two cards come with H.A.C.A, in the card picker: **HACA score** and **HACA overview**. The **Config** tab can also create a whole dashboard for you.

---

## Files Created by H.A.C.A

```
/config/
├── custom_components/config_auditor/   # Integration code
├── .haca_backups/files/                # a copy of each file before HACA changes it
│   ├── automations.yaml/               #   one folder per file, at the file's path
│   │   └── 20260314_143022.yaml
│   └── scripts.yaml/
│       └── 20260314_091500.yaml
└── haca_reports/                       # Generated reports
    ├── report_20260314_143022.pdf
    ├── report_20260314_143022.md
    └── report_20260314_143022.json
```

---

## License

MIT © JeanMarc-Labs

---

<div align="center">
<sub>H.A.C.A collects no data. All processing is local. AI uses only the LLMs configured in your Home Assistant.</sub>
</div>
