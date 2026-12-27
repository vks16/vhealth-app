# AI features and the MCP server

There are two ways to use AI with VHealth:

| | Who runs the model | What it does |
|---|---|---|
| Server AI | VHealth, through `LLM_BASE_URL` | Turns text into meals and workouts, suggests what to do today, writes meal and health plans |
| MCP | The user's own agent | Reads and writes the user's data with tools, using its own model |

## From text to a logged meal

`POST /api/v1/meals/log-text` takes a sentence. `server/app/services/llm_service.py` then:

1. checks that the plan includes server AI and has credits left, before any model call;
2. saves the raw text as a pending entry;
3. asks the model for JSON with a category, a time and a list of foods with portions and nutrients;
4. validates the answer with Pydantic, and on failure sends the error back and asks once more;
5. looks each food up in the catalog by name and alias, and uses catalog nutrients when the portion has a weight;
6. saves the items with the model's raw answer, and returns the meal and the day's summary.

If the second answer is invalid too, the entry is marked `failed` and the API returns `503 llm_invalid_json`. If the model can't be reached, it returns `503 llm_unavailable`. Workouts (`/exercises/log-text`) follow the same steps without the catalog.

Daily recommendations and generated plans ask for JSON as well. Their answers are checked to be valid JSON, without the schema check or the retry.

## Corrected answers as training data

An admin can verify an AI-logged item and correct its numbers. The raw text, the model's answer and the corrected values are kept side by side. `GET /api/v1/admin/exports/verified-meals` exports the verified ones as JSONL or CSV without personal details. Entries that people or outside agents logged themselves are left out.

## Choosing a model

| Variable | Example |
|---|---|
| `LLM_BASE_URL` | `http://llm:11434/v1` for the Ollama container |
| `LLM_API_KEY` | any text for Ollama, a real key for a cloud provider |
| `LLM_MODEL` | `qwen2.5:3b` |

## The MCP server

`/mcp` speaks JSON-RPC over HTTP (`initialize`, `tools/list`, `tools/call`). An agent signs in with a personal access token that has the `mcp` scope, or with an OAuth token the user granted.

| Tools | What they do |
|---|---|
| `get_profile`, `update_profile` | Goals, diet, allergies and targets |
| `log_meal_structured`, `log_meal_nutrients`, `update_meal_item`, `list_meals` | Meals |
| `log_exercise`, `list_exercises` | Workouts |
| `log_body_metric`, `list_body_metrics` | Weight and measurements |
| `log_habit`, `list_habits` | Water, sleep, steps and custom habits |
| `get_daily_summary`, `get_dashboard` | Totals and trends |
| `get_server_recommendations`, `generate_meal_plan`, `generate_health_plan` | Server AI, on plans that include it |

The first 14 never call the server's model. A call that passes a `user_id` is refused, because the token already says whose data it is. Calls count against a monthly limit.
