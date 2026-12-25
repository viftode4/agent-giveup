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
working" every ten seconds instead of an error; the proxy asks again and passes on the real answer when it comes.

    python3 hold.py https://api.anthropic.com 8788 &
    ANTHROPIC_BASE_URL=http://127.0.0.1:8788 claude -p "..."

When every request gets error 500 for five minutes, none of the nine agents finishes our task alone. With the proxy all nine do. To see it with the proxy:

    HOLD=1 python3 giveup.py codex 500 2100 300       # also refused, 429, 529
    python3 test_hold.py                              # the proxy alone, no agent, under a minute

How long each agent then waits is up to the agent. In a 30 minute outage Crush 1.2.1 still quits, after 20 minutes: it wants
the first real words within five minutes and asks four times. The other eight finished. Crush finishes too with
`"options": {"request_timeout": 0}` in `~/.config/crush/crush.json` (`crush+timeout` in giveup.py).

What it does not do: it does not repair an answer that breaks off halfway (the agent sees that, as before). A request that streams nothing
and is merely slow is waited for, not sent twice; only when the line itself is dead (checked every minute) does it ask again. A 429 that
means "out of credit" is held like any other, for six hours unless you give a third argument in hours. Mistakes in the
request (400, 401, 404) pass straight through. It listens on 127.0.0.1 only and writes no key, prompt or answer anywhere.

## A healthy model that is quiet for three minutes

`python3 ping.py 170` runs Crush against a service that says only `ping`, Anthropic's own sign of life, for 170 seconds before it answers.
Crush 1.2.1 hangs up after two minutes and asks again, four times, and never gets the answer. `python3 ping.py 170 0` sets its
`request_timeout` to 0, and it waits.

The same question for any of the nine:

    python3 giveup.py claude quiet 1800 240   # the reply opens, then 240 s of thought with only `ping`
    python3 giveup.py claude mute 1800 240    # not one byte for 240 s

Nothing fails here; the model only takes its time, afresh on each request. `requests_while_down` over 1 means the agent hung up and
asked again. In `quiet` the agents that speak an OpenAI or Gemini protocol get no sign of life at all, so theirs is the harder case.

The runs behind the published table are under Actions, with the version of every agent in the workflow file.

Made by SLIME
