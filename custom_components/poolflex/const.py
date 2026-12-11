"""Constants for the PoolFlex integration."""

from __future__ import annotations

import os

DOMAIN = "poolflex"
VERSION = "0.2.0"
PROGRAM = "hacs-integration"

# Only for development: point the integration at a local copy of the site.
API_BASE = os.environ.get("POOLFLEX_API_BASE", "https://www.getpoolflex.com").rstrip("/")
CONNECT_URL = f"{API_BASE}/connect?program={PROGRAM}"
PRIVACY_URL = f"{API_BASE}/privacy"

CONF_LABEL = "label"
CONF_SWITCH = "switch_entity"
CONF_POWER = "power_entity"
CONF_ON = "schedule_on"
CONF_OFF = "schedule_off"
CONF_REPORT = "report"
CONF_CODE = "code"
CONF_UNIT_ID = "unit_id"
CONF_TOKEN = "token"
CONF_PUMP_TYPE = "pump_type"

# "fixed": single speed, judged against the schedule entered here. "variable": a variable-speed
# pump with its own controller and schedule; its relay only supplies power (stays on).
PUMP_FIXED = "fixed"
PUMP_VARIABLE = "variable"
PUMP_TYPES = [PUMP_FIXED, PUMP_VARIABLE]

UPDATE_INTERVAL_S = 60
HISTORY_S = 24 * 3600
STEP_S = 300

ISSUE_TOKEN_REJECTED = "token_rejected"
