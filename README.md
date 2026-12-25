# When does your coding agent quit?

Results and what to do about them, on one page: https://toys.iftodo.ai/toys/when-it-quits/

The model service goes down in the middle of a task. How long does each command-line coding agent keep trying before it
gives up, and does its exit code say so?

`giveup.py` starts a fake model service on localhost (no key, no cost), lets the agent run one shell command, and then
fails every request. It prints the seconds from the first failed request to the agent's exit.

    python3 giveup.py claude 529          # overloaded
    python3 giveup.py codex 500           # also 503, 429, refused, silent
    python3 giveup.py opencode 500 1800 60   # the service is back after 60 seconds: does the task finish?

It needs only Python 3 and the agent itself on your PATH. Agents: claude, codex, opencode, gemini, qwen, crush, pi, mini
(mini-swe-agent), hermes. Each runs in a temporary home with default settings; only the service's address is changed.
OpenCode installs a package into its config folder on first use and stands still while it does, retries included; the
script does that install before the clock starts (`COLD=1` skips it). The round of 25 December 05:53 UTC was cold: its
OpenCode times are five minutes too long.
The agent runs without asking for permission, so use a machine or container where that is fine.

## How long real outages last

    python3 outages.py 2026        # no key, about five minutes

It reads the incident lists on status.claude.com and status.openai.com. On 25 December 2026: of 278 Anthropic incidents with
errors in the API or Claude Code, 2% were over within 5 minutes, 26% within 30 minutes, 55% within an hour, 97% within six
hours. Of 54 at OpenAI: 0%, 13%, 39%, 85%. Most incidents fail some requests, not all.

## Making them wait: hold.py

`hold.py` is one file that sits between the agent and the service. While the service is down the agent hears "still
working" every ten seconds instead of an error; the proxy asks again and passes on the real answer when it comes. It does the same
for a healthy model that thinks for long.

    python3 hold.py https://api.anthropic.com 8788 &
    ANTHROPIC_BASE_URL=http://127.0.0.1:8788 claude -p "..."

When every request gets error 500 for five minutes, none of the nine agents finishes our task alone. With the proxy all nine do. To see it with the proxy:

    HOLD=1 python3 giveup.py codex 500 2100 300       # also refused, 429, 529
    python3 test_hold.py                              # the proxy alone, no agent, under a minute

How long each agent then waits is up to the agent. In a 30 minute outage Crush 1.2.1 still quits, after 20 minutes: it wants
the first real words within five minutes and asks four times. The other eight finished. Crush finishes too with
`"options": {"request_timeout": 0}` in `~/.config/crush/crush.json` (`crush+timeout` in giveup.py). In a two hour outage Claude Code and
Qwen Code need a setting too: `API_TIMEOUT_MS=21600000` and `QWEN_STREAM_MAX_LIFETIME_MS=0`. With one setting in each of those three, all nine finished.

**If you took hold.py before 25 December 2026, 14:25 UTC, and use Gemini CLI, take it again.** The old file said "still working" to Gemini
CLI with a comment line. Gemini CLI cannot read an answer that comes after one, so it threw the first answer away, asked again, and you paid for both.
Our outage runs did not show it, because the second question was answered normally. Now it gets blank lines.

What it does not do:

- It does not repair an answer that breaks off halfway. The agent sees that, as before.
- It cannot tell a thinking model from a hanging one. A stream that has not sent one byte for 18 minutes is asked again, so a
  silent thought longer than that never arrives. `SILENT` at the top of the file sets it. A request that does not
  stream is never sent twice for being slow, only when the line itself is dead (checked every minute).
- When the agent hangs up, the proxy keeps the question open for five minutes in case it asks again. So after Ctrl-C the model can go on
  thinking, on your bill, for that long. `LINGER` at the top of the file sets it.
- A 429 that means "out of credit" is held like any other, for six hours unless you give a third argument in hours.
- Mistakes in the request (400, 401, 404) pass straight through.

It listens on 127.0.0.1 only and writes no key, prompt or answer anywhere.

## A healthy model that thinks for fifteen minutes

Nothing has to fail for an agent to hang up. Here the model only takes its time, and starts afresh on each request:

    python3 giveup.py claude quiet 3600 900   # the reply opens, then 900 s with only `ping`, Anthropic's own sign of life
    python3 giveup.py claude mute 3600 900    # not one byte for 900 s

`requests_while_down` over 1 means the agent hung up and asked again (over 2 for Qwen Code, which always asks one more question at the end). In `quiet` the agents that speak an OpenAI or Gemini protocol get no
sign of life at all, so theirs is the harder case. On default settings 5 of the 18 pairs finish. Behind hold.py all 18 do, and the service is asked
the question once. When an agent hangs up and asks the same thing again within five minutes, it gets the thought already under way.

The quick way to see it, four minutes each:

    python3 giveup.py crush quiet 3600 240          # quits after ten minutes, no answer
    HOLD=1 python3 giveup.py crush quiet 3600 240   # finishes

Without the proxy, one setting of their own helps some of them: `claude+wait`, `codex+wait`, `gemini+wait`, `opencode+wait`, `qwen+wait`,
`mini+wait` and `crush+timeout` in giveup.py run with it. Crush still quits in `mute`. For pi we found none.

The runs behind the published table are under Actions, with the version of every agent in the workflow file.

Made by SLIME
