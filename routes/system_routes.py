from html import escape
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute

from core.config import settings


router = APIRouter(tags=["Service"])

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

GROUP_ORDER = [
    "Service",
    "Authentication",
    "Seasons",
    "Teams",
    "Players",
    "Media",
    "Gallery",
    "Countries",
    "Matches",
    "Statistics",
    "Roster",
    "Settings",
    "Apps",
    "Webhooks",
    "Assistant",
    "Documentation",
]

METHOD_ORDER = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 3, "DELETE": 4}

DESCRIPTIONS = {
    ("GET", "/"): "HTML index of every registered endpoint",
    ("GET", "/health"): "HTML page showing the API service is live",
    ("POST", "/auth/login"): "Authenticate an admin and receive a bearer token",
    ("POST", "/auth/logout"): "End the current admin session on this device",
    ("POST", "/auth/refresh"): "Reissue the bearer token with the claims the database holds now",
    ("GET", "/auth/login-request"): "A sign-in from another device that this session can approve",
    ("POST", "/auth/login-request/approve"): "Log out this device and allow the other sign-in",
    ("POST", "/auth/login-request/deny"): "Keep this session and decline the other sign-in",
    ("POST", "/auth/login-request/claim"): "Collect the token after the current session approves",
    ("POST", "/auth/login-request/take"): "Take the session from the other device without waiting",
    ("POST", "/auth/forgot-password"): "Email a reset code for a username that has an email address",
    ("POST", "/auth/reset-code/verify"): "Check a reset code and get a one-time ticket for setting the new password",
    ("POST", "/auth/reset-password"): "Set a new password with the reset ticket (or the code) for that username",
    ("POST", "/auth/bootstrap"): "Create the first admin; only available on an empty admin table",
    ("GET", "/auth/me"): "Get the authenticated admin and their permissions",
    ("POST", "/auth/mfa/email-code"): "Email a sign-in code for a sign-in that needs a second factor",
    ("POST", "/auth/mfa/passkey-options"): "WebAuthn challenge for finishing a sign-in with a passkey",
    ("POST", "/auth/mfa/verify"): "Finish a sign-in with an email code, authenticator code, or passkey",
    ("POST", "/auth/password-code"): "Email a code to the signed-in admin before a password change or first activation",
    ("POST", "/auth/password-code/verify"): "Check the emailed code and get a one-time password change ticket",
    ("POST", "/auth/change-password"): "Set the signed-in admin's new password with a change ticket",
    ("GET", "/auth/mfa"): "The signed-in admin's second sign-in factors",
    ("PUT", "/auth/mfa/email"): "Turn email sign-in codes on or off for the signed-in admin",
    ("POST", "/auth/mfa/totp"): "Start authenticator app setup and get the QR code link",
    ("POST", "/auth/mfa/totp/confirm"): "Confirm authenticator app setup with a code from the app",
    ("DELETE", "/auth/mfa/totp"): "Remove the authenticator app",
    ("POST", "/auth/mfa/passkeys/options"): "WebAuthn challenge for saving a new passkey",
    ("POST", "/auth/mfa/passkeys"): "Save a passkey for the signed-in admin",
    ("DELETE", "/auth/mfa/passkeys/{passkey_id}"): "Remove one of the signed-in admin's passkeys",
    ("POST", "/admins/{admin_id}/email-code"): "Email a code to your own new email address before saving it",
    ("GET", "/permissions"): "List every permission an admin user can hold",
    ("GET", "/permissions/tree"): "Permissions grouped by section and area, with parent links and ready-made roles",
    ("GET", "/admins"): "List admin users and their permissions",
    ("GET", "/admins/{admin_id}"): "Get an admin user and their permissions",
    ("POST", "/admins"): "Create an admin user, optionally with initial permissions",
    ("PATCH", "/admins/{admin_id}"): "Change your own profile, or switch another active admin on or off with the update permission",
    ("PUT", "/admins/{admin_id}/avatar"): "Upload or link your own profile picture",
    ("DELETE", "/admins/{admin_id}/avatar"): "Remove your own profile picture",
    ("PUT", "/admins/{admin_id}/permissions"): "Replace an admin user's permissions within the caller's own permissions",
    ("DELETE", "/admins/{admin_id}"): "Delete an admin user",
    ("GET", "/docs"): "Interactive API documentation",
    ("GET", "/redoc"): "ReDoc API documentation",
    ("GET", "/openapi.json"): "OpenAPI schema",
    ("GET", "/countries/"): "List countries",
    ("GET", "/countries/{country_id}"): "Get a country by id",
    ("POST", "/countries/"): "Create a country",
    ("PATCH", "/countries/{country_id}"): "Update a country",
    ("DELETE", "/countries/{country_id}"): "Delete a country",
    ("GET", "/teams/"): "List teams",
    ("GET", "/teams/{team_id}"): "Get a team by id",
    ("POST", "/teams/"): "Create a team",
    ("PATCH", "/teams/{team_id}"): "Update a team",
    ("PUT", "/teams/{team_id}/logo"): "Upload a cropped team logo, or save a public image link and the frame to show",
    ("DELETE", "/teams/{team_id}/logo"): "Remove a team logo so the default shows",
    ("DELETE", "/teams/{team_id}"): "Delete a team",
    ("GET", "/players/"): "List players",
    ("GET", "/players/profiles"): "List player profiles and season totals",
    ("GET", "/players/{player_id}"): "Get a player by id",
    ("POST", "/players/"): "Create a player",
    ("PATCH", "/players/{player_id}"): "Update a player",
    ("PUT", "/players/{player_id}/avatar"): "Upload a cropped player picture, or save a public image link and the frame to show",
    ("DELETE", "/players/{player_id}/avatar"): "Remove a player picture so the default shows",
    ("DELETE", "/players/{player_id}"): "Delete a player",
    ("GET", "/media/defaults"): "Get the default player and team picture URLs",
    ("GET", "/gallery/seasons"): "List seasons that have a public gallery, with each season's cover",
    ("GET", "/gallery"): "List published photos for one shown season",
    ("GET", "/gallery/{item_id}/file"): "Download one published photo or video file",
    ("GET", "/gallery/{item_id}"): "Get one published photo so a shared link can open it",
    ("GET", "/admin/gallery"): "List gallery photos for the admin console, including drafts",
    ("POST", "/gallery"): "Save one uploaded photo or one public image link as a draft",
    ("PATCH", "/gallery/{item_id}"): "Edit a photo's caption, seasons, date or published state",
    ("PUT", "/gallery/order"): "Save the gallery order for the whole library, or for one season when a season is chosen",
    ("PUT", "/seasons/{season_id}/gallery-cover"): "Choose the cover photo for a season",
    ("POST", "/gallery/bulk"): "Publish, hide, add seasons or delete up to 100 photos",
    ("DELETE", "/gallery/{item_id}"): "Remove a photo. An owned Cloudinary file is deleted afterwards",
    ("GET", "/seasons/"): "List seasons",
    ("GET", "/seasons/{season_id}"): "Get a season by id",
    ("POST", "/seasons/"): "Create a season",
    ("PUT", "/seasons/{season_id}"): "Update a season",
    ("DELETE", "/seasons/{season_id}"): "Delete a season",
    ("GET", "/seasons/{season_id}/teams"): "List teams taking part in a season",
    ("POST", "/seasons/{season_id}/teams"): "Add a team to a season",
    ("DELETE", "/seasons/{season_id}/teams/{team_id}"): "Remove a team from a season",
    ("GET", "/seasons/{season_id}/schedule"): "Get the match schedule for a season",
    ("POST", "/seasons/{season_id}/schedule"): "Build or rebuild the league fixtures for an upcoming season",
    ("GET", "/seasons/{season_id}/league-table"): "Get the league table for a season",
    ("GET", "/settings"): "Get competition settings",
    ("PUT", "/settings"): "Update competition settings",
    ("GET", "/apps/me"): "Verify an X-API-Key credential and inspect its granted scopes",
    ("GET", "/apps"): "List registered external apps and allowed permission scopes",
    ("POST", "/apps"): "Create an external app and issue a one-time API key",
    ("PATCH", "/apps/{app_id}"): "Update an external app's name, scopes, expiration or active state",
    ("POST", "/apps/{app_id}/rotate"): "Rotate an external app's API key",
    ("DELETE", "/apps/{app_id}"): "Revoke an external app's API key",
    ("GET", "/webhooks"): "List registered outbound webhooks and available event topics",
    ("POST", "/webhooks"): "Register an outbound webhook and issue a one-time signing secret",
    ("PATCH", "/webhooks/{webhook_id}"): "Update a webhook's name, URL, subscribed events or active state",
    ("POST", "/webhooks/{webhook_id}/rotate-secret"): "Rotate a webhook's HMAC signing secret",
    ("POST", "/webhooks/{webhook_id}/test"): "Send a signed test ping to a webhook immediately",
    ("GET", "/webhooks/{webhook_id}/deliveries"): "List recent delivery attempts for a webhook",
    ("DELETE", "/webhooks/{webhook_id}"): "Delete an outbound webhook",
    ("GET", "/assistant/status"): "Whether Striker has an AI provider that can answer right now",
    ("POST", "/assistant/public/chat"): "Ask Striker about league data (read only, rate limited)",
    ("POST", "/assistant/admin/chat"): "Ask Striker as the signed-in admin; changes need confirmation",
    ("POST", "/assistant/admin/confirm"): "Confirm or cancel a change Striker prepared",
    ("GET", "/matches"): "List matches",
    ("GET", "/matches/next-order"): "Get the next match order for a season",
    ("GET", "/matches/{match_id}"): "Get a match by id",
    ("POST", "/matches"): "Create a match",
    ("PATCH", "/matches/{match_id}"): "Update a match",
    ("GET", "/matches/{match_id}/stats"): "Get player stats for a match",
    ("PUT", "/matches/{match_id}/stats"): "Save player stats for a match",
    ("DELETE", "/matches/{match_id}"): "Delete a match",
    ("GET", "/notifications/capabilities"): "Which match alerts and calendar connections this server can offer",
    ("POST", "/notifications/subscriptions"): "Subscribe this device to match alerts",
    ("PUT", "/notifications/subscriptions"): "Change which match alerts this device receives",
    ("DELETE", "/notifications/subscriptions"): "Turn match alerts off for this device",
    ("POST", "/calendar/feeds"): "Create a calendar link that stays up to date",
    ("GET", "/calendar/feeds/{token}.ics"): "Download the subscribed season calendar",
    ("DELETE", "/calendar/feeds/{token}"): "Revoke a calendar link",
    ("GET", "/calendar/matches/{match_id}.ics"): "Download one match as a calendar file that will not stay up to date",
    ("POST", "/calendar/google/connect"): "Start connecting an admin's Google Calendar",
    ("GET", "/calendar/google/callback"): "Finish connecting Google Calendar",
    ("POST", "/calendar/microsoft/connect"): "Start connecting an admin's Microsoft calendar",
    ("GET", "/calendar/microsoft/callback"): "Finish connecting a Microsoft calendar",
    ("GET", "/stats/head-to-head"): "Head-to-head record for two teams",
    ("GET", "/stats/season/{season_id}/top-coin-potters"): "Top coin potters in a season",
    ("GET", "/stats/season/{season_id}/players"): "Player statistics for a season",
    ("POST", "/rosters/assign"): "Assign a player to a season team's roster (at least two players, no upper limit).",
    ("DELETE", "/rosters/remove"): "Remove a player from a season roster",
    ("GET", "/rosters/team/{team_id}"): "Get a team roster for a season",
    ("GET", "/rosters/player/{player_id}"): "Get a player's season history",
    ("GET", "/rosters/season/{season_id}"): "Get every roster in a season",
    ("GET", "/rosters/season/{season_id}/teams"): "Get team player history for a season",
}

DOC_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


def _render(template_name: str, **values: str) -> str:
    css = (STATIC_DIR / "base.css").read_text(encoding="utf-8")
    html = (STATIC_DIR / template_name).read_text(encoding="utf-8")
    html = html.replace("{{BASE_CSS}}", css)
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", value)
    return html


def _page_headers() -> dict[str, str]:
    return {"Cache-Control": "no-store"}


def _query_info(field) -> dict:
    name = getattr(field, "alias", None) or field.name
    default = getattr(field, "default", None)
    if type(default).__name__ == "PydanticUndefinedType":
        return {"name": name, "required": True, "default": None}
    return {"name": name, "required": False, "default": default}


def _query_token(query: dict) -> str:
    if query["default"] is None:
        return escape(query["name"])
    return f'{escape(query["name"])}={escape(str(query["default"]))}'


def _query_note(query: dict) -> str:
    if query["required"]:
        return f'{query["name"]} required'
    if query["default"] is None:
        return f'{query["name"]} optional'
    return f'{query["name"]} optional, default {query["default"]}'


def _path_sort_key(path: str) -> str:
    return path.replace("{", "~")


def _description(method: str, path: str, name: str) -> str:
    text = DESCRIPTIONS.get((method, path))
    if text:
        return text
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else path


def _group_name(route) -> str:
    if route.path in DOC_PATHS:
        return "Documentation"
    tags = getattr(route, "tags", None) or []
    if tags:
        return str(tags[0])
    return "Other"


def _iter_routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            for child in original.routes:
                if isinstance(child, APIRoute):
                    yield child
            continue
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if path in DOC_PATHS and methods:
            yield route


def _collect(app) -> list[dict]:
    rows = []
    for route in _iter_routes(app):
        if route.path == "/docs/oauth2-redirect":
            continue
        methods = sorted(
            (method for method in route.methods if method not in {"HEAD", "OPTIONS"}),
            key=lambda method: METHOD_ORDER.get(method, 9),
        )
        if not methods:
            continue
        dependant = getattr(route, "dependant", None)
        query = [_query_info(field) for field in dependant.query_params] if dependant else []
        has_body = bool(dependant.body_params) if dependant else False
        calls = [dependency.call for dependency in dependant.dependencies] if dependant else []
        permissions = [code for call in calls for code in getattr(call, "permission_codes", ())]
        protected = bool(permissions) or any(getattr(call, "__name__", "") == "get_current_admin" for call in calls)
        for method in methods:
            rows.append({
                "group": _group_name(route),
                "method": method,
                "path": route.path,
                "query": query,
                "body": has_body,
                "protected": protected,
                "permissions": permissions,
                "description": _description(method, route.path, route.name),
            })
    rows.sort(key=lambda row: (
        GROUP_ORDER.index(row["group"]) if row["group"] in GROUP_ORDER else len(GROUP_ORDER),
        row["group"],
        _path_sort_key(row["path"]),
        METHOD_ORDER.get(row["method"], 9),
    ))
    return rows


def _render_groups(rows: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["group"], []).append(row)

    blocks = []
    for name, items in groups.items():
        endpoints = []
        for item in items:
            method = item["method"].lower()
            query = ""
            if item["query"]:
                query = f'<span class="query">?{"&".join(_query_token(part) for part in item["query"])}</span>'
            notes = [_query_note(part) for part in item["query"]]
            if item["permissions"]:
                notes.append("Permission: " + " or ".join(item["permissions"]))
            elif item["protected"]:
                notes.append("Bearer token required")
            if item["body"]:
                notes.append("JSON body")
            note_html = ""
            if notes:
                note_html = f'<p class="notes">{escape(" · ".join(notes))}</p>'
            endpoints.append(
                "<li class=\"endpoint\">"
                f'<span class="method method-{method}">{escape(item["method"])}</span>'
                f'<code class="path">{escape(item["path"]).replace("/", "/<wbr>")}{query}</code>'
                f'<p class="desc">{escape(item["description"])}</p>'
                f"{note_html}"
                "</li>"
            )
        label = "route" if len(items) == 1 else "routes"
        blocks.append(
            "<section class=\"group\">"
            "<header>"
            f"<h2>{escape(name)}</h2>"
            f"<span>{len(items)} {label}</span>"
            "</header>"
            f'<ul class="endpoints">{"".join(endpoints)}</ul>'
            "</section>"
        )
    return "".join(blocks)


@router.get("/", response_class=HTMLResponse, summary="Endpoint index")
def endpoint_index(request: Request):
    rows = _collect(request.app)
    count = len(rows)
    noun = "route" if count == 1 else "routes"
    html = _render(
        "index.html",
        APP_NAME=escape(settings.APP_NAME),
        APP_ENV=escape(settings.APP_ENV),
        ENDPOINT_SUMMARY=escape(
            f"{count} {noun}, grouped by resource. Paths are shown as they are registered."
        ),
        GROUPS=_render_groups(rows),
    )
    return HTMLResponse(html, headers=_page_headers())


@router.get("/health", response_class=HTMLResponse, summary="Health page")
def health_page():
    html = _render(
        "health.html",
        APP_NAME=escape(settings.APP_NAME),
        APP_ENV=escape(settings.APP_ENV),
    )
    return HTMLResponse(html, headers=_page_headers())
