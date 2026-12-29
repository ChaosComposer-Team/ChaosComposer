# Scaling test results

Run against the live Azure backend on 29 December 2026, 16:08 to 16:14 UTC, with 3 simulated
players per game. No real players were using the app.

## Summary

- **All 36 games completed with no failed requests**, up to 20 games (60 players) at once.
- **Throughput rose 18 times for 20 times the games**, from 2.3 to 41.9 requests per second,
  while average response time stayed between 327 and 435 ms.
- **Azure added backend instances automatically.** The first game after a quiet period used 13,
  of which 12 were new. Two more were added during the 10-game run.
- **Instances did not grow in step with load.** Once 13 to 15 were awake, they handled 20 games
  without Azure adding more. The backend's limit was not reached.

![Throughput, response time and instances at 1, 5, 10 and 20 games](scaling-results.svg)

## Multi-room performance

Measured by the load-test client, so times include the network.

| Games | Players | Completed | Requests | Failed | Duration | Requests/s | Average | 95th percentile |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3 | 1/1 | 29 | 0 | 12.5 s | 2.3 | 430 ms | 1,619 ms |
| 5 | 15 | 5/5 | 145 | 0 | 10.6 s | 13.7 | 358 ms | 1,301 ms |
| 10 | 30 | 10/10 | 290 | 0 | 12.1 s | 24.0 | 327 ms | 1,008 ms |
| 20 | 60 | 20/20 | 580 | 0 | 13.8 s | 41.9 | 435 ms | 1,536 ms |

95th percentile response time by step, in ms:

| Step | 1 game | 5 games | 10 games | 20 games |
|---|---:|---:|---:|---:|
| Create room | 206 | 186 | 160 | 174 |
| Join | 176 | 324 | 230 | 288 |
| Ready | 251 | 246 | 260 | 243 |
| Start | 264 | 224 | 237 | 226 |
| Submit prompt (includes an AI moderation call) | 2,031 | 1,808 | 1,166 | 2,544 |
| Get assignment | 161 | 164 | 164 | 755 |
| Submit pattern | 606 | 451 | 439 | 853 |
| Get room | 178 | 142 | 164 | 380 |

Submitting a prompt is the slowest step because it waits for an AI moderation check.
At 20 games, "Get assignment" took longer for the client, but its server time stayed at about
62 ms. The extra delay was therefore outside the function code, for example in the network,
request queueing or the single test computer.

## Azure instance count

From Application Insights: the separate backend instances that answered requests in each run.

| Run | Instances used | New in this run | Busiest second (requests) | Server average | Server 95th percentile |
|---|---:|---:|---:|---:|---:|
| Cold start, 1 game | 13 | 12 | 4 | 1,547 ms | 4,104 ms |
| 1 game | 13 | 0 | 5 | 350 ms | 1,555 ms |
| 5 games | 13 | 0 | 23 | 272 ms | 1,495 ms |
| 10 games | 15 | 2 | 41 | 237 ms | 912 ms |
| 20 games | 15 | 0 | 97 | 241 ms | 862 ms |

Azure logged no server errors, no Cosmos DB throttling (429) and no AI rate limiting. A few
requests at the edges of a run fall outside its time window, so the server figures cover
93 to 99% of each run's requests.

### Cold start

The first game began while the app was idle and took 73 seconds, against 12.5 seconds for the
same game once warm. Its early requests kept landing on new instances, each needing about
5 seconds to start. Keeping one or more instances always ready would reduce this, at extra cost.

## Method

1. One cold game, then 1, 5, 10 and 20 games starting together, with a 45-second gap between runs.
2. Each game: create, join, ready, start, submit prompts, three composing rounds, then reach the
   listening stage. The host then ended the game, outside the measurements.
3. The test used `backend/load_test.py` through a small wrapper, because the script was still
   sending patterns to an old address. The script has since been fixed.

## Limits of this test

- Each level was run once, for 11 to 14 seconds. These are short bursts, not sustained load.
- The levels ran in order on an app that was already warm, so the instance counts are not
  independent of each other.
- Simulated players act without pausing, so each game is much busier than a real one.
- It did not cover SignalR connections, voting, results or the AI analysis after a game. The Free
  SignalR tier allows about 20 connections, so **20 real games of 3 players would exceed it**.
  That is the first scaling limit to remove, by moving to a paid SignalR tier.
- Showing instances growing with load would need a longer, heavier run.
