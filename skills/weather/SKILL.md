---
name: weather
description: Retrieves current weather and today's forecast for a user-provided city. Use when the user asks about weather, temperature, rain, or today's forecast.
---

# Weather

Retrieve concise and reliable weather information for the requested city.

Do not invent weather data. If the source is unavailable or a requested field is missing, state this explicitly or omit the missing field.

## Input

1. Determine the city from the user's request.
2. Normalize the city to its English name in Latin script before constructing the request. For example, use `Warsaw`, not `Варшава`.
3. If the city is not provided, ask the user for it.
4. Do not infer the user's location unless the user explicitly allows it.
5. By default, return current conditions and today's forecast.
6. If the user requests another day or period, use only data actually available from the weather source.

## Workflow

### Retrieve weather

Use `wttr.in`.

This skill defines an instruction, not a `weather` tool. In this agent, request the command through the available `exec` tool.

URL-encode the city name, use HTTPS, limit the request time, and reduce the JSON response with `jq` before returning it to the agent. The `exec` command must be a single line: do not use literal `\\n` characters or line-continuation backslashes. Do not request the full document without this reduction.

Use this command verbatim except for the value of `CITY`. The response is captured before it reaches `jq`, so a failed `curl` exits the command instead of being masked by the pipeline. Do not alter, shorten, or combine its `jq` filter:

```sh
CITY='Warsaw'; ENCODED_CITY=$(jq -rn --arg city "$CITY" '$city | @uri'); PAYLOAD=$(curl -fsSL --max-time 10 "https://wttr.in/${ENCODED_CITY}?format=j1") || exit $?; printf '%s' "$PAYLOAD" | jq -c 'def compact: with_entries(select(.value != null and .value != "")); {current: ((.current_condition[0] // {}) | {temperatureC: .temp_C, feelsLikeC: .FeelsLikeC, conditions: .weatherDesc[0].value, humidity: .humidity, windKph: .windspeedKmph, windDirection: .winddir16Point} | compact), forecasts: [.weather[]? | ({date, highC: .maxtempC, lowC: .mintempC, maxChanceOfRain: ([.hourly[]?.chanceofrain? | tonumber?] | max)} | compact)]} | compact'
```

For multiple cities, make one `exec` call per normalized city. Do not join city names with commas and do not assume `wttr.in` returns a combined response. The Executor can request one tool call at a time; retrieve each city in a separate iteration, then wait until all requested cities have observations before drafting the answer.

Make no more than one request per city. One retry for that city is allowed only if the first request fails because of a temporary network error.

### Parse response

Use only fields actually present in the reduced response.

Current conditions:

* temperature: `current.temperatureC`
* feels-like temperature: `current.feelsLikeC`
* conditions: `current.conditions`
* humidity: `current.humidity`
* wind speed: `current.windKph`
* wind direction: `current.windDirection`

Forecasts:

* date: `forecasts[].date`
* high: `forecasts[].highC`
* low: `forecasts[].lowC`
* chance of rain: `forecasts[].maxChanceOfRain`

For a requested day other than today, select the forecast whose `date` is that requested date. Do not identify tomorrow with a fixed array index such as `.weather[1]`.

When summarizing chance of rain, use the highest numeric value available for the requested period.

Do not output:

* `null`
* `undefined`
* missing values
* fabricated values
* inferred precipitation probabilities

If a field is unavailable, omit it unless the missing information is essential to answering the user's question.

## Output

Answer in the user's language.

Keep the response concise unless the user explicitly asks for details.

For a general weather request, provide:

1. current conditions;
2. current and feels-like temperature;
3. the requested day's high and low;
4. chance of rain, if available;
5. wind or humidity only when useful.

Return one filled-in weather report only; do not reproduce a template, placeholders, or a second copy of the report. Fill the response only with values returned by the source.

## Constraints

* Weather retrieval is read-only.
* Do not infer the user's city.
* Do not make additional unrelated network requests.
* Do not use weather data from previous runs as current data.
* Do not claim that data is current if the request to `wttr.in` failed.
* Prefer omitting unavailable details over guessing.
