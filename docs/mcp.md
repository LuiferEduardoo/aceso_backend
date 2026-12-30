# Aceso MCP server

Aceso exposes a remote [Model Context Protocol](https://modelcontextprotocol.io) server so AI
assistants (Claude Code, Claude Desktop, other MCP clients) can read and update your gym,
health, running and planner data.

- **URL:** `https://api.aceso.luifereduardoo.com/mcp` (locally: `http://127.0.0.1:8000/mcp`)
- **Transport:** Streamable HTTP, stateless (JSON responses, no server-side sessions)
- **Auth:** your own Aceso API key. Session tokens (JWT) are rejected.

Every tool acts only on the data of the user who owns the key, and only within the key's
scopes.

## 1. Create an API key

API keys are managed with a logged-in session (not with another API key):

```bash
curl -X POST https://api.aceso.luifereduardoo.com/auth/api-keys \
  -H "Authorization: Bearer <your access token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Claude", "scopes": ["gym:read", "gym:write", "planner:read"]}'
```

The response contains the plaintext key (`aceso_...`) **once**; store it safely. You can add
`"expires_at": "2027-01-01T00:00:00Z"` to make it expire.

### Picking scopes

There are 8 scopes, `<module>:<access>`, with modules `gym`, `health`, `running`, `planner`
and access `read` or `write`. `write` does **not** imply `read`: an assistant that should
both look at and change your planner needs `planner:read` and `planner:write`.

Grant only what the assistant needs. A read-only assistant (e.g. for weekly reviews) only
needs the `:read` scopes.

## 2. Connect a client

Claude Code, with the key in `X-API-Key`:

```bash
claude mcp add --transport http aceso https://api.aceso.luifereduardoo.com/mcp \
  --header "X-API-Key: aceso_..."
```

Some clients can only set `Authorization`; the key is accepted there too:

```bash
claude mcp add --transport http aceso https://api.aceso.luifereduardoo.com/mcp \
  --header "Authorization: Bearer aceso_..."
```

Use exactly `/mcp` (no trailing slash).

## 3. Tools

`tools/list` only returns the tools your key's scopes allow. Dates are `YYYY-MM-DD`;
datetimes are ISO 8601 with an offset (e.g. `2026-12-14T09:00:00-05:00`). Planner days are
calendar days in the server's `TIMEZONE` (default `America/Bogota`).

### Gym

| Tool | Scope | What it does |
|---|---|---|
| `list_exercises` | `gym:read` | List your own exercises |
| `get_exercise` | `gym:read` | Get one exercise |
| `create_exercise` | `gym:write` | Create an exercise from scratch |
| `update_exercise` | `gym:write` | Update fields of an exercise |
| `get_exercise_history` | `gym:read` | Completed sets and intervals of an exercise per session, newest first |
| `set_exercise_photo` | `gym:write` | Set or replace an exercise photo from `image_url` (recommended) or `image_base64` |
| `search_exercise_catalog` | `gym:read` | Search the catalog of ready-made exercises by name, muscle, equipment or type |
| `add_catalog_exercise` | `gym:write` | Add a catalog exercise to your exercises, optionally with another name |
| `link_exercise_to_catalog` | `gym:write` | Show a catalog animation on one of your exercises, or remove it (`catalog_id: null`) |
| `list_routines` | `gym:read` | List routines (workout templates) with their weekdays |
| `get_routine` | `gym:read` | Get one routine |
| `create_routine` | `gym:write` | Create a routine with ordered exercises, targets and optional weekdays |
| `apply_routine` | `gym:write` | Schedule a planned session from a routine on a date |
| `add_week_sessions` | `gym:write` | Plan a whole week from the routines' weekdays or by repeating the previous week |
| `list_sessions` | `gym:read` | Workout calendar between two dates |
| `get_session` | `gym:read` | Get a session with exercises, sets and intervals |
| `create_session` | `gym:write` | Create a session, optionally with nested exercises/sets/intervals |
| `update_session` | `gym:write` | Update date, status, times or notes |
| `add_session_exercise` | `gym:write` | Add an exercise to a session |
| `add_set` | `gym:write` | Add a set to a session exercise |
| `update_set` | `gym:write` | Update a set (and optionally replace its intervals) |
| `list_weight_suggestions` | `gym:read` | Weights exceeded in at least 2 completed sets of a session, against the routine or the exercise |
| `accept_weight_suggestion` | `gym:write` | Save the suggested weight in the routine or the exercise (after the user confirms) |

### Health

| Tool | Scope | What it does |
|---|---|---|
| `get_daily_summaries` | `health:read` | Steps, distance, calories, heart rate, stress per day |
| `get_samples` | `health:read` | Time series of one metric (max 31 days) |
| `get_sleep` | `health:read` | Sleep sessions with stages and score |

### Running

| Tool | Scope | What it does |
|---|---|---|
| `list_plans` | `running:read` | List training plans with their planned runs |
| `get_plan` | `running:read` | Get one training plan |
| `list_planned_runs` | `running:read` | Planned runs between two dates |
| `list_activities` | `running:read` | Recorded (Strava) activities between two dates |
| `get_activity` | `running:read` | Get one activity |
| `create_plan` | `running:write` | Create a training plan with optional runs |
| `add_planned_run` | `running:write` | Add a planned run to a plan |
| `update_planned_run` | `running:write` | Update a planned run / link the activity that fulfilled it |

### Planner

| Tool | Scope | What it does |
|---|---|---|
| `get_agenda` | `planner:read` | Per-day events, tasks and habits between two dates |
| `list_events` | `planner:read` | Calendar events between two dates |
| `create_event` | `planner:write` | Create a calendar event |
| `update_event` | `planner:write` | Update a calendar event |
| `delete_event` | `planner:write` | Delete a calendar event |
| `list_tasks` | `planner:read` | List tasks, filtered by status and due dates |
| `create_task` | `planner:write` | Create a task |
| `update_task` | `planner:write` | Update a task |
| `complete_task` | `planner:write` | Mark a task as done |
| `reopen_task` | `planner:write` | Reopen a task |
| `list_resolutions` | `planner:read` | List New Year's resolutions, optionally of one year |
| `create_resolution` | `planner:write` | Create a resolution, optionally with a measurable goal |
| `update_resolution` | `planner:write` | Update a resolution's progress, status or details |
| `list_habits` | `planner:read` | List habits |
| `log_habit` | `planner:write` | Check in a habit for a day |
| `unlog_habit` | `planner:write` | Remove a habit check-in |
| `get_habit_stats` | `planner:read` | Streaks and completion rate between two dates |

Planner writes trigger the same automatic Google Calendar sync as the REST API (when
`GOOGLE_SYNC_ENABLED` is on and Google is connected).

`add_week_sessions` takes any date of the week (`week_start`), a `source` and an optional
`not_before` (your current date, so days already gone are not filled):

- `routines`: one session per routine and weekday (0 = Monday .. 6 = Sunday) set on the routine.
- `previous_week`: the sessions of the week before, on the same weekdays. Those from a routine
  use its current targets; the others copy their exercises and sets as pending.

Sessions already on the calendar are never duplicated, so it is safe to repeat; the result says
what was created and how many already existed (`skipped_existing`). The assistant should ask
which source to use if you did not say.

Weight suggestions compare a session with its routine. When no routine plans the exercise they
use its `working_weight_kg` or, if it has none, the weight reached in its previous session; the
suggestion's `target` says which (`routine` or `exercise`). Accepting one for an exercise also
raises the pending sets that were at the previous weight in later planned sessions.

The exercise catalog is shared and read-only; `search_exercise_catalog` tells which of your
exercises is already linked to each entry (`linked_exercise`). The assistant should look at
`list_exercises` before adding one, and link an exercise you already have instead of adding it
again: linking keeps its name, sets and history. The image URLs in the results are relative to
the API root and public.

`set_exercise_photo` accepts JPEG, PNG and WEBP up to `MAX_UPLOAD_BYTES` (5 MB by default).
`image_url` must be a public `https` link on the default port, without credentials; private
and internal addresses are refused and at most 3 redirects are followed.

Not available through MCP: API key management, removing exercise photos, health ingest, and the
Garmin, Strava and Google connect/sync flows. Use the REST API or the web app for those.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| HTTP 401 `Missing API key` | No `X-API-Key` / `Authorization: Bearer aceso_...` header | Add the header to the client config |
| HTTP 401 `Invalid API key` | Wrong, revoked or mistyped key | Create a new key |
| HTTP 401 `API key has expired` | The key's `expires_at` has passed | Create a new key |
| HTTP 401 `... accepts API keys only` | A session JWT was sent as the bearer token | Use an `aceso_...` API key |
| A tool you expect is missing | The key lacks its scope (`write` does not imply `read`) | `PATCH /auth/api-keys/{id}` with the needed scopes, then reconnect the client |
| Tool error `API key lacks the '<scope>' scope ...` | The tool was called by name without that scope | Same as above |
| Tool error `... not found` | The id does not exist or belongs to another user | Look the id up with a `list_*` tool first |
| HTTP 307 / 404 | The URL is not exactly `/mcp` | Remove any trailing slash or extra path |

Some MCP clients react to a 401 by starting an OAuth login. Aceso does not offer OAuth for
MCP; fix the API key header instead.
