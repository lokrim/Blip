# Demonstrate Blip

Use the [hosted dashboard](https://blip-gray.vercel.app) or [run Blip locally](../README.md#run-locally). For a local recording, [enable Gemini](OPERATIONS.md#enable-gemini-explanations) before you start. Sign in before recording.

1. Before recording, save `https://httpbingo.org/status/204`, `https://httpbingo.org/delay/3`, and `https://httpbingo.org/status/503`. Collect at least three samples so the response-time chart has a visible line. Start each fresh check [from GitHub Actions](OPERATIONS.md#run-a-check-manually-in-github) or [from a local shell](OPERATIONS.md#run-a-check-locally).
2. Leave one slot free and add `https://httpbingo.org/status/204?demo=recording` on camera. Show its Pending state, then trigger a fresh check and refresh Blip when the run finishes.
3. Show UP, SLOW, and DOWN with the last check time and 24-hour uptime. Open **Response time** on the healthy row and hover over a sample to show its time and latency. Point out **HTTP 503** and the failed retry on the DOWN row.
4. Click **Explain** on the DOWN row. Compare Gemini's possible explanation with the recorded HTTP 503 and retry outcome.
5. Remove the temporary site you added on camera. If sharing the deployment, keep the three sample sites so reviewers can see the charts and try **Explain**. See the [code walkthrough](CODE_WALKTHROUGH.md) for the path from the scheduler to the dashboard and from **Explain** to Gemini.
